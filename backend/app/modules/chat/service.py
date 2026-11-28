"""Orchestration du flux de réponse (AD-11) : le module `chat` n'écrit aucune table.

La finalisation du message assistant passe par `sessions.service` ; le pipeline est un port injecté.
Aucun texte de question ni de réponse n'est journalisé.

Architecture : UNE tâche productrice exécute le pipeline (tous ses `yield` dans la même tâche, donc compatible
avec `asyncio.timeout`, anyio ou httpx à cheval sur plusieurs événements) et dépose ses événements dans une file ;
le générateur de trames lit la file, finalise puis émet. Ordre garanti : `fin` n'est envoyé qu'après une
finalisation réussie ; la trame est sérialisée AVANT la finalisation, donc un échec de sérialisation compte comme
une panne du pipeline (message `erreur`) et jamais comme une erreur envoyée pour un message déjà `ok`.

Citations (story 3.8) : l'événement INTERNE `citations` du pipeline (jamais émis) porte le texte à enregistrer (marqueurs
invalides retirés) et les Sources citées. À `fin`, texte, statut, décision, issue ET Sources s'écrivent dans UNE
transaction, et les `SourceCitee` sont relues dans cette même transaction (`sessions.service.sources_du_message`, qui lit
les Extraits par `documents.service`). Seulement ensuite : `sources` (s'il y a au moins une Source) puis `fin`. Échec de la
transaction (base indisponible) : rien d'écrit, `erreur` `SERVICE_INDISPONIBLE`, ni `sources` ni `fin`.

Résumé glissant (story 4.3) : quand une Réponse `ok` est écrite et que `fin` a été émis, `garantir` (appelée par la réponse HTTP
une fois le corps envoyé) appelle UNE fois `sessions.service.planifier_resume` dans une tâche d'arrière-plan : la Réponse n'attend
jamais le résumé ; aucune tâche pour une Réponse `retiree`, `interrompue` ou `erreur`. Point d'appel unique, placé après la
finalisation, donc après le contrôle de sortie (le pipeline contrôle avant `fin`, stories 5.6 et 5.7).

Retrait (stories 5.6 et 5.7) : le pipeline émet `retrait` puis `fin` `statut: retiree`. `retrait` est RETENU jusqu'à l'écriture :
UNE transaction passe le message à `retiree` avec `motif_retrait`, un `contenu` VIDE (le texte retiré n'est ni affiché, ni
conservé, ni réinjecté) et ses Sources conservées (jamais renvoyées, aucun événement `sources`) ; seulement ensuite UN événement
de garde-fou `reponse_retiree` (motif seul, jamais un texte) est journalisé par la fonction injectable `journaliser_retrait`
(`guardrails.service.journaliser` par défaut, remplaçable par un collecteur en mémoire), puis `retrait` et `fin` sont émis. Un
texte `interrompue` (Stop, coupure) subit avant son écriture le contrôle déterministe de fuite (`detecteur_fuite`) : s'il
fuit, il est écrit `retiree` / `contenu_non_conforme` avec un contenu vide ; une réponse `erreur` qui fuit est écrite sans texte.

Reprise (2026-11-26) : à l'`etape` `reprise` du pipeline (Réponse jugée non soutenue, régénérée une fois), le texte accumulé
et la production des Sources sont remis à zéro. À partir de ce refus, tout ce qui n'aboutit pas à un `fin` (Stop, coupure,
délai global, panne, événement non sérialisable) écrit la Réponse `retiree` (contenu vide, `sources_insuffisantes`, ou le
motif d'un `retrait` déjà reçu ; `contenu_non_conforme` si la reprise partielle fuit), jamais le texte refusé ni la reprise non
contrôlée ; flux encore ouvert : `retrait` puis `fin`. Une reprise qui échoue sur une panne (fournisseur, délai, incident ;
jamais un Stop) compte UNE `erreur` (story 6.1) bien que la Réponse soit écrite `retiree`.
Les échecs de vérification du compte et de la Session (AR-31) gardent leurs règles.

Exercice apporté (story 9.4, interrupteur actif) : `analyser_question` reçoit l'état de l'énoncé en cours, applique la règle
d'intention de `chat.exercice` et refuse après le classement, sans rien écrire, un long message qui n'est pas un exercice. Les
phrases fixes de fin arrivent du pipeline (dernier `jeton` puis seconde production `citations`).

Conversation (story 9.1) : `fin` sans décision écrit `decision` et `issue` nuls ; l'événement `fin` garde `issue` `ok` (champ
obligatoire du contrat), que le rejeu redonne.

Complément hors des cours (story 9.2) : le texte d'une Réponse `ok` est celui du pipeline, déjà normalisé (marqueur
compris). Quand l'`etape` `generation` porte un `ModeComplement` (interrupteur allumé), le texte d'une réponse `interrompue` ou
`erreur` suit les mêmes règles (`chat.complement.normaliser_texte_partiel`), et le contrôle de fuite repasse sur ce texte
normalisé (`interrompue` : `retiree` ; `erreur` : sans texte).

Complément web (story 3.11) : la production porte aussi les Sources web (titre, URL, domaine et extrait FIGÉS, valeurs du
service de recherche) ; elles s'écrivent avec les Sources de cours, dans la même transaction, et `fin.web_non_consulte` est
écrit avec le texte, le statut, la décision et l'issue. `sources` sépare `cours` (cours et visuel) et `web`.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass

import psycopg

from app.core.errors import ErreurApplicative
from app.core.guardrails import ConfigGardeFous
from app.modules.admin import service as admin_service  # compteurs d'usage (story 6.1) : service, jamais le repository (AR-3)
from app.modules.admin.evenements import DOCUMENT_CITE, QUESTION_MATIERE, SENTINELLE
from app.modules.auth import service as auth_service
from app.modules.chat import sse
from app.modules.chat.controles import MOTIF_NON_CONFORME, MOTIF_SOURCES
from app.modules.chat.citations import retirer_marqueurs
from app.modules.chat.complement import normaliser_texte_partiel
from app.modules.chat.exercice import EtatEnonce, trop_longue_hors_exercice
from app.modules.chat.pipeline import autonome_retenue
from app.modules.chat.quiz import EtatQuiz, resoudre_intention
from app.modules.chat.schemas import FinEvenement, JetonEvenement, RetraitEvenement, SourcesEvenement, charge
from app.modules.guardrails import service as guardrails_service
from app.modules.sessions import service as sessions_service
from app.modules.sessions.schemas import SourceCitee
from app.ports.llm_client import ErreurLLM, Intention, LLMClient, LLMQuotaEpuise
from app.ports.pipeline_reponse import (
    ContexteSession,
    DemandeReponse,
    EvenementSSE,
    ModeComplement,
    PanneDeReprise,
    PipelineReponse,
    ProductionSources,
    RepriseGeneration,
)
from app.ports.session_auth import EtatSession, SessionAuth

journal = logging.getLogger("app.chat")

# Charges utiles de l'événement `erreur` émis par le serveur sans événement du pipeline (contrat complet en story 3.2).
ERREUR_PANNE = {"type": "panne", "code": "ERREUR_INTERNE"}
ERREUR_DELAI = {"type": "panne", "code": "FOURNISSEUR_IA_INDISPONIBLE"}  # délai maximal de génération dépassé
ERREUR_SESSION_SUPPRIMEE = {"type": "panne", "code": "SESSION_SUPPRIMEE"}  # écriture finale refusée, rien écrit
ERREUR_SERVICE_INDISPONIBLE = {"type": "panne", "code": "SERVICE_INDISPONIBLE"}  # transaction de fin en échec (story 3.8)
# Vérification du flux en cours (story 3.13, AR-31) : compte désactivé, session d'authentification révoquée ; rien n'est écrit.
ERREUR_COMPTE_DESACTIVE = {"type": "panne", "code": "COMPTE_DESACTIVE"}
ERREUR_CONNEXION_EXPIREE = {"type": "panne", "code": "CONNEXION_EXPIREE"}

# Résultats d'une finalisation : écrite ; refusée parce que la Session (donc le message) n'existe plus ; refusée parce
# que le message n'est plus `en_generation` (reclassé `interrompue` par le balayage) ; impossible (panne de base :
# `INDISPONIBLE`, rien d'écrit) ; ou refusée comme valeur invalide (erreur de programmation : `ECHEC`).
ECRITE, SUPPRIMEE, RECLASSE, ECHEC, INDISPONIBLE = "ecrite", "supprimee", "reclasse", "echec", "indisponible"

_TACHES_DE_FOND: set[asyncio.Future] = set()


def _taches_terminee(tache: asyncio.Future) -> None:
    _TACHES_DE_FOND.discard(tache)
    if not tache.cancelled() and tache.exception() is not None:
        journal.error("Planification du résumé en échec : %s", type(tache.exception()).__name__)


TAILLE_FILE = 64
FENETRE_COMPTE_SECONDES = 60  # fenêtre fixe de la limite par compte (story 5.2)
ESSAIS_FINALISATION = 2
PAUSE_ENTRE_ESSAIS = 0.2


@dataclass(frozen=True)
class AnalyseQuestion:
    """Issue de la classification d'une question acceptée : `question_autonome` (`None` sans contexte : la question d'origine
    sert de question de recherche), `sujet_sensible` (repris dans `fin`), `intention` (story 9.1) et les indications du
    complément (story 9.2)."""

    question_autonome: str | None
    sujet_sensible: bool
    intention: Intention = "question"
    propre_a_la_classe: bool = False
    besoin_web: bool = False
    enonce: str | None = None  # story 9.4 : énoncé en cours, sur la voie de l'exercice seulement
    quiz: str | None = None  # story 9.6 : quiz en cours, pour sa correction seulement


async def analyser_question(
    pipeline: PipelineReponse,
    pool,
    garde_fous: ConfigGardeFous,
    question: str,
    contexte: ContexteSession,
    *,
    appliquer_refus: bool = True,
    pii_confirmee: bool = False,
    etat_enonce: EtatEnonce | None = None,
    etat_quiz: EtatQuiz | None = None,
) -> AnalyseQuestion:
    """Classification et réécriture de la question (stories 3.6 et 5.1), calculées AVANT la création des messages et
    l'ouverture du flux, pour TOUTE question (y compris le premier message d'une Session) : UN seul appel du petit modèle.

    SEUL POINT D'ACCROCHAGE de la décision. Échec (sortie non conforme après le nouvel essai, délai, quota) : échec fermé,
    `503 FOURNISSEUR_IA_INDISPONIBLE` en JSON (`503 IA_CREDIT_EPUISE` quand le crédit du fournisseur est épuisé), rien d'écrit,
    aucun événement journalisé, jamais de repli sur la question d'origine. Refus (`appliquer_refus`, catégorie `injection` ou `contenu_inacceptable` dont le niveau atteint le seuil) :
    UNE écriture du journal puis `422 REFUS_GARDE_FOU`, aucun message ni titre ni compteur écrit. Régénération et relance d'une
    question déjà enregistrée (`appliquer_refus=False`) : le texte n'a pas changé et a déjà été accepté ; la réécriture et le
    drapeau `sujet_sensible` sont recalculés par le même appel, mais aucun refus de catégorie ni confirmation n'est appliqué.
    Story 5.4 : `donnees_personnelles` au niveau voulu donne `422 PII_CONFIRMATION_REQUISE` (un événement `pii_detectee`, rien
    d'écrit) sauf `pii_confirmee` (la seule catégorie ignorée). Sans contexte,
    `question_autonome` est ignorée (sauf sur la voie de l'exercice, voir `pipeline.autonome_retenue`). Ni la question ni la réécriture ne figurent dans l'erreur ou les journaux.

    Story 9.4 : `etat_enonce` n'est fourni que lorsque l'exercice est actif. L'intention retenue suit `chat.exercice.resoudre` ;
    pour un NOUVEAU message (`appliquer_refus`), plus de 2 000 caractères hors exercice donnent, après les refus et la confirmation
    qui gardent la priorité, le `422 QUESTION_TROP_LONGUE` ordinaire, rien d'écrit.

    Story 9.6 : `etat_quiz` n'est fourni que lorsque la voie du quiz est active (`etat_enonce` l'est alors aussi). La règle
    d'intention des deux voies est `chat.quiz.resoudre_intention` ; les intentions du quiz gardent la limite de 2 000
    caractères."""
    precedent = None if etat_enonce is None else etat_enonce.precedent
    quiz_en_cours = None if etat_quiz is None else etat_quiz.precedent
    try:
        classification = await pipeline.classer(
            question,
            contexte,
            **({} if appliquer_refus else {"avec_couverture": False}),
            **({} if precedent is None else {"enonce": precedent}),
            **({} if quiz_en_cours is None else {"quiz": quiz_en_cours}),
        )  # relance, régénération : aucun refus, donc aucune contre-vérification par le cours
    except ErreurLLM as exc:  # LLMIndisponible (dont quota, refus) et SortieNonConforme
        journal.error("Classification de la question impossible : %s", type(exc).__name__)
        await admin_service.enregistrer_erreur(pool)  # story 6.1 : UNE panne de l'assistant avant le flux, hors transaction métier
        if isinstance(exc, LLMQuotaEpuise):  # crédit du fournisseur épuisé : panne durable, code dédié (aucun nouvel essai)
            raise ErreurApplicative("IA_CREDIT_EPUISE", "Crédit du fournisseur d'IA épuisé.", 503) from None
        raise ErreurApplicative("FOURNISSEUR_IA_INDISPONIBLE", "Fournisseur d'IA indisponible.", 503) from None
    if appliquer_refus:
        await guardrails_service.exiger_question_acceptable(pool, classification, garde_fous, pii_confirmee)
    # L'intention n'est rendue qu'après les refus et la confirmation de données personnelles, qui gardent la priorité.
    intention, enonce, quiz = classification.intention, None, None
    if etat_enonce is not None:
        intention, enonce, quiz = resoudre_intention(intention, question, etat_enonce, etat_quiz, nouveau=appliquer_refus)
        if appliquer_refus and trop_longue_hors_exercice(intention, question):
            raise sessions_service.question_trop_longue()
    autonome = autonome_retenue(classification.question_autonome, bool(contexte.messages), enonce)
    return AnalyseQuestion(
        autonome,
        classification.sujet_sensible,
        intention,
        classification.propre_a_la_classe,
        classification.besoin_web,
        enonce,
        quiz,
    )


async def controler_debit(pool, reglages, proprietaire_id) -> None:
    """Limites de débit d'une question ou d'une régénération (story 5.2), AVANT la classification et tout appel de modèle.

    Par compte et par minute (`LIMITE_QUESTIONS_PAR_MINUTE`) : chaque tentative qui l'atteint compte, refusée ensuite ou non
    (la classification a un coût) ; `POST …/messages` et `…/regenerate` consomment le MÊME compteur (portée `compte_question`).
    Puis flux simultanés (`FLUX_SIMULTANES_MAX`) : nombre de réponses `en_generation` du propriétaire plus récentes que le
    délai d'abandon, lu par `sessions.service` (jamais par un accès de `guardrails` aux messages). Dans les deux cas `429
    RATE_LIMITED` avec `retry_after`, JSON avant le flux, rien d'écrit ; l'événement `limite_minute` est journalisé une fois
    par fenêtre et par clé. Base indisponible : `503 SERVICE_INDISPONIBLE` (jamais « autorisé par défaut »). Un rejeu d'un
    `client_message_id` déjà enregistré n'appelle pas cette fonction (il n'est pas compté)."""
    compte = str(proprietaire_id)
    sel = reglages.sel_ip
    await guardrails_service.appliquer_limite(
        pool, "compte_question", compte, reglages.limite_questions_par_minute, FENETRE_COMPTE_SECONDES, sel, "limite_minute"
    )
    try:
        async with asyncio.timeout(guardrails_service.DELAI_BASE_SECONDES):
            async with pool.connection() as connexion:
                async with connexion.transaction():
                    en_cours = await sessions_service.compter_generations_en_cours(
                        connexion, proprietaire_id, reglages.generation_orpheline_secondes
                    )
    except Exception as exc:  # base, pool saturé, délai ; CancelledError n'est pas interceptée
        journal.error("Comptage des flux en cours indisponible : %s", type(exc).__name__)
        raise guardrails_service.service_indisponible() from None
    if en_cours >= reglages.flux_simultanes_max:
        await refuser_flux(pool, reglages, proprietaire_id)


async def refuser_flux(pool, reglages, proprietaire_id) -> None:
    """`429 RATE_LIMITED` des flux simultanés (`retry_after` court de la configuration) et événement `limite_minute` une fois par
    fenêtre. Appelée par `controler_debit` (contrôle précoce, avant la classification) et par la route quand le contrôle
    atomique de `sessions.service.exiger_place_de_flux` refuse (course entre deux envois)."""
    retry_after = reglages.flux_simultanes_retry_after_secondes
    await guardrails_service.journaliser_une_fois_par_fenetre(
        pool, "limite_minute", "compte_question", str(proprietaire_id), retry_after, reglages.sel_ip
    )
    raise guardrails_service.rate_limited(retry_after)


def _erreur_de_finalisation(resultat: str) -> dict:
    """Charge de l'événement `erreur` quand l'écriture de fin n'a pas abouti (rien n'est écrit)."""
    if resultat == SUPPRIMEE:
        return ERREUR_SESSION_SUPPRIMEE
    if resultat == INDISPONIBLE:
        return ERREUR_SERVICE_INDISPONIBLE
    return ERREUR_PANNE


class VerificationFlux:
    """Vérification du flux en cours (AR-31, story 3.13) : appelée toutes les 10 s et avant l'écriture finale. Renvoie `None`
    si tout est valide, sinon la charge utile de l'événement `erreur` (type `panne`) : `COMPTE_DESACTIVE` (profil désactivé),
    `SESSION_SUPPRIMEE` (compte supprimé, ou Session qui n'existe plus ou n'est plus celle de l'appelant) ou `CONNEXION_EXPIREE` (session
    d'authentification révoquée, port `SessionAuth`). Ordre : compte, Session, authentification. Une indisponibilité (base,
    Supabase Auth) n'est PAS un échec de vérification : elle est journalisée (sans donnée) et la génération continue ; la
    base en panne fait de toute façon échouer l'écriture finale (`SERVICE_INDISPONIBLE`). Le jeton n'est jamais journalisé."""

    def __init__(
        self,
        pool,
        session_auth: SessionAuth,
        jeton: str,
        proprietaire_id,
        session_id,
        expire_a: float | None = None,
        horloge: Callable[[], float] = time.time,
    ) -> None:
        self._expire_a = expire_a  # `exp` du jeton d'accès de la requête initiale (secondes Unix)
        self._horloge = horloge
        self._pool = pool
        self._session_auth = session_auth
        self._jeton = jeton
        self._proprietaire_id = proprietaire_id
        self._session_id = session_id

    async def __call__(self) -> dict | None:
        try:
            async with self._pool.connection() as connexion:
                async with connexion.transaction():
                    profil = await auth_service.profil_existant(connexion, self._proprietaire_id)
                    if profil is None:
                        return ERREUR_SESSION_SUPPRIMEE  # compte supprimé (story 8.1) : sa Session a disparu avec lui, rien n'est écrit
                    if not profil["actif"]:
                        return ERREUR_COMPTE_DESACTIVE
                    if not await sessions_service.session_du_proprietaire(
                        connexion, self._proprietaire_id, self._session_id
                    ):
                        return ERREUR_SESSION_SUPPRIMEE
        except Exception as exc:  # CancelledError n'est pas interceptée
            journal.error("Vérification du flux (base) en échec : %s", type(exc).__name__)
        if self._jeton_expire():
            # Le jeton d'accès (1 h) a expiré pendant le flux : ce n'est PAS une révocation, et la session ne peut plus être
            # interrogée avec lui (Supabase répondrait `bad_jwt`). La vérification de la session d'authentification est
            # suspendue jusqu'à la fin du flux (limite documentée) ; compte et Session restent vérifiés.
            return None
        try:
            etat = await self._session_auth.verifier(self._jeton)
        except Exception as exc:
            journal.error("Vérification du flux (authentification) en échec : %s", type(exc).__name__)
            return None
        if etat is EtatSession.REVOQUEE and not self._jeton_expire():  # expiré pendant l'appel : pas une révocation
            return ERREUR_CONNEXION_EXPIREE
        return None

    def _jeton_expire(self) -> bool:
        return self._expire_a is not None and self._horloge() >= self._expire_a


async def rejouer_reponse(reponse: sessions_service.ReponseRejouee) -> AsyncIterator[str]:
    """Rejeu d'une Réponse `ok` stockée (story 3.13), SANS appel au modèle ni réécriture ni écriture. Contrat du rejeu : un seul
    événement `jeton` portant le texte COMPLET enregistré (omis si le texte est vide : aveu `AUCUNE_SOURCE_FIABLE`), puis
    `sources` (s'il y a au moins une Source, schéma `SourceCitee` de `GET …/messages`), puis `fin` avec `decision`, `issue` et
    `web_non_consulte` et `sujet_sensible` enregistrés (story 5.5) ; `issue` vaut `ok` pour une ligne sans issue : ligne ancienne,
    ou réponse de conversation (story 9.1 : `decision` et `issue` nuls en base).
    Aucun événement `etape` : le client n'a rien à montrer d'une recherche qui n'a pas lieu."""
    if reponse.contenu:
        yield sse.trame("jeton", charge(JetonEvenement(texte=reponse.contenu)))
    if reponse.sources:
        yield sse.trame(
            "sources",
            charge(
                SourcesEvenement(
                    message_id=reponse.message_id,
                    cours=[source for source in reponse.sources if source.type != "web"],
                    web=[source for source in reponse.sources if source.type == "web"],
                )
            ),
        )
    yield sse.trame(
        "fin",
        charge(
            FinEvenement(
                message_id=reponse.message_id,
                statut="ok",
                decision=reponse.decision,
                issue=reponse.issue or "ok",
                web_non_consulte=reponse.web_non_consulte,
                sujet_sensible=reponse.sujet_sensible,
            ),
            exclude_none=False,
        ),
    )


async def _rien() -> None:
    return None


def flux_de_rejeu(reponse: sessions_service.ReponseRejouee) -> sse.ReponseFlux:
    """Réponse HTTP SSE du rejeu (rien à finaliser : `apres` ne fait rien)."""
    return sse.ReponseFlux(rejouer_reponse(reponse), _rien, media_type="text/event-stream", headers=sse.EN_TETES_SSE)


class _FinDeFlux:
    """Le pipeline s'est terminé (normalement ou non) ; `panne` donne la charge utile d'erreur à émettre."""

    def __init__(self, panne: dict | None = None) -> None:
        self.panne = panne


async def _produire(pipeline: PipelineReponse, demande: DemandeReponse, file: asyncio.Queue, delai_max: float) -> None:
    try:
        async with asyncio.timeout(delai_max):
            async for evenement in pipeline.executer(demande):
                await file.put(evenement)
        await file.put(_FinDeFlux())
    except TimeoutError:
        journal.error("Délai maximal de génération dépassé")
        await file.put(_FinDeFlux(ERREUR_DELAI))
    except Exception as exc:  # CancelledError n'est pas interceptée
        journal.error("Pipeline de réponse en échec : %s", type(exc).__name__)
        await file.put(_FinDeFlux(ERREUR_PANNE))


def _sans_nul(texte: str) -> str:
    return texte.replace("\x00", "")  # Postgres refuse le caractère nul dans un `text`


def _texte_sans_source(fragments: list[str]) -> str:
    """Texte enregistré d'une réponse qui n'aboutit pas (`erreur`, `interrompue`, panne du pipeline) : AUCUNE Source n'est
    écrite, donc aucun marqueur de citation ne doit rester (jamais de marqueur pendant)."""
    return retirer_marqueurs(_sans_nul("".join(fragments)))


async def _compter_sources(connexion, sources) -> None:
    """Compteurs de la première Réponse `ok` d'une question (story 6.1), DANS la transaction de sa finalisation : UN
    `question_matiere` par Matière distincte citée et UN `document_cite` par Document distinct cité (`document_id` et `matiere_id`
    copiés de la Source au moment de la citation), jamais par marqueur `[n]` ni pour une Source web (seules les Sources de cours et
    de vision arrivent ici). Ordre déterministe (identifiants croissants) : deux transactions concurrentes verrouillent les
    lignes dans le même ordre, sans interblocage."""
    matieres = sorted({s.matiere_id for s in sources if s.matiere_id is not None}, key=str)
    documents: dict = {}
    for source in sources:
        documents.setdefault(source.document_id, source.matiere_id)
    for matiere_id in matieres:
        await admin_service.enregistrer_evenement(connexion, QUESTION_MATIERE, matiere_id=matiere_id)
    for document_id in sorted(documents, key=str):
        await admin_service.enregistrer_evenement(
            connexion, DOCUMENT_CITE, matiere_id=documents[document_id] or SENTINELLE, document_id=document_id
        )


class FluxReponse:
    """Une réponse en cours : `trames()` pour le corps, `garantir()` appelée par la réponse HTTP en toute circonstance."""

    def __init__(
        self,
        pool,
        pipeline: PipelineReponse,
        demande: DemandeReponse,
        delai_maintien: float,
        delai_max: float,
        verificateur: Callable[[], Awaitable[dict | None]] | None = None,
        delai_verification: float = 10.0,
        llm_resume: LLMClient | None = None,
        parametres_resume: sessions_service.ParametresResume | None = None,
        detecteur_fuite: Callable[[str], bool] | None = None,
        journaliser_retrait: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        # Stories 5.6 et 5.7 : `detecteur_fuite` (contrôle déterministe de fuite du prompt, texte -> fuit ?) s'applique au texte
        # d'une réponse `interrompue` ou `erreur` avant son écriture ; `journaliser_retrait(motif)` écrit l'événement de
        # garde-fou `reponse_retiree` (défaut : `guardrails.service.journaliser`, remplaçable par un collecteur en mémoire).
        self._detecteur_fuite = detecteur_fuite
        # Génération terminée, contrôle de sortie en cours (`etape` verification vue) : le texte n'est pas encore contrôlé et ne
        # doit JAMAIS être écrit (Stop, délai, annulation) ; `_retrait_retenu` : motif du `retrait` reçu, pas encore écrit.
        self._controle_en_cours = False
        self._retrait_retenu: str | None = None
        self._mode_complement: ModeComplement | None = None  # story 9.2 : posé à l'`etape` generation, interrupteur allumé
        self._reprise: RepriseGeneration | None = None  # posé au premier refus : sans `fin`, la seule issue est le retrait
        self._panne_de_reprise = False  # `retrait` du pipeline dû à une panne pendant la reprise : à compter à l'écriture
        self._journaliser_retrait_injecte = journaliser_retrait
        self._llm_resume = llm_resume  # story 4.3 : port du petit modèle pour le résumé (absent : aucun résumé)
        self._parametres_resume = parametres_resume
        self._resume_a_planifier = False  # vrai après l'écriture d'une Réponse `ok` : `garantir` planifie le résumé UNE fois
        self._tache_controle: asyncio.Future | None = None
        self._fin_en_attente: tuple | None = None  # arguments de la finalisation `ok` en attente du contrôle final
        self._verificateur = verificateur  # story 3.13 : `VerificationFlux` (AR-31) ; absent = aucune vérification
        self._delai_verification = delai_verification
        self._pool = pool
        self._pipeline = pipeline
        self._demande = demande
        self._delai_maintien = delai_maintien
        self._delai_max = delai_max
        self._demarre = False
        self._taches: list[asyncio.Future] = []  # finalisations lancées (attendues par `garantir`)
        self._sources_ecrites: list[SourceCitee] = []  # Sources relues dans la transaction de la dernière finalisation `ecrite`
        self.trames = self._trames()

    async def _tenter(
        self,
        statut: str,
        contenu: str,
        decision: str | None = None,
        issue: str | None = None,
        production: ProductionSources | None = None,
        web_non_consulte: bool = False,
        motif_retrait: str | None = None,
        sujet_sensible: bool = False,
    ) -> str:
        """Finalisation en une transaction, deux essais courts ; `ECRITE`, `SUPPRIMEE` (zéro ligne : la Session n'existe
        plus), `RECLASSE` (zéro ligne : message déjà finalisé ou reclassé), `INDISPONIBLE` (base en échec après deux
        essais) ou `ECHEC` (valeur invalide ; journal sans donnée). Avec `production`, les Sources s'écrivent avec le
        texte et le statut, puis sont relues (Extraits compris) dans la même transaction. Un échec lié aux DONNÉES des
        sources (valeur refusée par Postgres, clé étrangère violée) ne fait pas perdre la réponse : l'essai suivant écrit
        le texte SANS source et sans marqueur de citation (une seule fois) ; seule une panne de base fait échouer."""
        if statut == "retiree":
            contenu = ""  # invariant (migration 0022) : le texte d'une réponse retirée n'est jamais écrit, repli compris
        sources = production.sources if production is not None else ()
        sources_web = production.sources_web if production is not None else ()
        for essai in range(ESSAIS_FINALISATION):
            try:
                async with self._pool.connection() as connexion:
                    async with connexion.transaction():
                        ecrit = await sessions_service.finaliser_message(
                            connexion,
                            self._demande.proprietaire_id,
                            self._demande.message_assistant_id,
                            statut,
                            contenu,
                            decision,
                            issue,
                            sources,
                            web_non_consulte,
                            sources_web,
                            motif_retrait,
                            sujet_sensible,
                        )
                        if ecrit:
                            if statut == "ok" and ecrit.premiere_reponse_ok and sources:
                                await _compter_sources(connexion, sources)  # story 6.1 : même transaction que la Réponse
                            self._sources_ecrites = (  # une Réponse `retiree` conserve ses Sources mais ne les renvoie jamais
                                await sessions_service.sources_du_message(
                                    connexion,
                                    self._demande.proprietaire_id,
                                    self._demande.session_id,
                                    self._demande.message_assistant_id,
                                )
                                if (sources or sources_web) and statut == "ok"
                                else []
                            )
                            return ECRITE
                        statut_actuel = await sessions_service.statut_message(
                            connexion, self._demande.proprietaire_id, self._demande.message_assistant_id
                        )
                return SUPPRIMEE if statut_actuel is None else RECLASSE
            except ValueError as exc:  # décision ou issue invalide : erreur de programmation, ni rejeu ni pause
                journal.error("Finalisation refusée (valeur invalide) : %s", type(exc).__name__)
                return ECHEC
            except Exception as exc:  # CancelledError n'est pas interceptée
                journal.error("Finalisation du message en échec (essai %d) : %s", essai + 1, type(exc).__name__)
                if (sources or sources_web) and isinstance(exc, (psycopg.DataError, psycopg.IntegrityError)):
                    sources, sources_web, contenu = (), (), retirer_marqueurs(contenu)  # repli : la réponse sans Source plutôt que rien
                    continue
                if essai + 1 < ESSAIS_FINALISATION:
                    await asyncio.sleep(PAUSE_ENTRE_ESSAIS)
        return INDISPONIBLE

    async def _ecrire(
        self,
        statut: str,
        contenu: str,
        decision: str | None,
        issue: str | None,
        production: ProductionSources | None,
        web_non_consulte: bool,
        motif_retrait: str | None,
        sujet_sensible: bool = False,
        panne: bool = False,
    ) -> str:
        """Écriture puis suites, DANS la tâche non annulable de `_finaliser` (une annulation du flux, par exemple un client
        coupé, ne les perd jamais) : Réponse `ok` écrite = résumé à planifier ; Réponse `retiree` écrite = UN événement de
        garde-fou (motif seul), jamais avant l'écriture ni si elle a échoué ; Réponse `erreur` (ou `retiree` après une reprise)
        écrite pour une `panne` = UN compteur `erreur` (story 6.1), hors de la transaction de la Réponse, dont l'échec ne change rien."""
        resultat = await self._tenter(
            statut, contenu, decision, issue, production, web_non_consulte, motif_retrait, sujet_sensible
        )
        if resultat == ECRITE and panne:
            await admin_service.enregistrer_erreur(self._pool)
        if resultat == ECRITE and statut == "ok":
            self._resume_a_planifier = True  # le résumé sera évalué après l'émission de `fin` (`garantir`)
        elif resultat == ECRITE and statut == "retiree":
            await self._journaliser_reponse_retiree(motif_retrait or MOTIF_NON_CONFORME)
        return resultat

    async def _finaliser(
        self,
        statut: str,
        contenu: str,
        decision: str | None = None,
        issue: str | None = None,
        production: ProductionSources | None = None,
        web_non_consulte: bool = False,
        motif_retrait: str | None = None,
        sujet_sensible: bool = False,
        panne: bool = False,
    ) -> str:
        # Non annulable : une annulation du flux n'interrompt pas l'écriture (le résultat reste celui demandé).
        tache = asyncio.ensure_future(
            self._ecrire(
                statut, contenu, decision, issue, production, web_non_consulte, motif_retrait, sujet_sensible, panne
            )
        )
        self._taches.append(tache)
        return await asyncio.shield(tache)

    def _fuit(self, texte: str) -> bool:
        """Le texte révèle-t-il le prompt système (contrôle déterministe de fuite) ? Un détecteur défaillant compte pour une
        fuite (échec fermé) ; sans détecteur, aucun contrôle."""
        if self._detecteur_fuite is None or not texte:
            return False
        try:
            return bool(self._detecteur_fuite(texte))
        except Exception as exc:
            journal.error("Détecteur de fuite en échec : %s", type(exc).__name__)
            return True

    def _texte_sur(self, texte: list[str]) -> str:
        """Texte d'une réponse `erreur` : sans marqueur de citation, et VIDE s'il fuit ou si le contrôle de sortie avait commencé
        (texte non contrôlé)."""
        if self._controle_en_cours:
            return ""
        brut = _sans_nul("".join(texte))
        if self._fuit(brut):
            return ""
        partiel = self._normaliser_complement(retirer_marqueurs(brut))
        return "" if self._normalise_fuit(partiel) else partiel

    def _normalise_fuit(self, partiel: str) -> bool:
        """Story 9.2 : le retrait d'un marqueur ou d'un numéro peut reformer ce que le texte brut ne montrait pas."""
        return self._mode_complement is not None and self._fuit(partiel)

    def _normaliser_complement(self, texte: str) -> str:
        """Story 9.2 : marqueur d'un texte partiel ; interrupteur éteint (aucun `ModeComplement`), texte inchangé."""
        if self._mode_complement is None:
            return texte
        return normaliser_texte_partiel(texte, self._mode_complement.admis)

    async def _journaliser_reponse_retiree(self, motif: str) -> None:
        """UN événement `reponse_retiree` (motif seul) par message retiré, après l'écriture ; sans effet sur la réponse."""
        try:
            if self._journaliser_retrait_injecte is not None:
                await self._journaliser_retrait_injecte(motif)
            else:
                await guardrails_service.journaliser(self._pool, "reponse_retiree", motif)
        except Exception as exc:  # aucune donnée dans le journal technique
            journal.error("Journalisation du retrait en échec : %s", type(exc).__name__)

    async def _interrompre(self, texte: list[str]) -> None:
        """Écriture d'une réponse interrompue (Stop, coupure) : si son texte fuit, elle est écrite `retiree` (contenu vide,
        `contenu_non_conforme`) et l'événement `reponse_retiree` est journalisé (story 5.7). Si la génération était terminée (contrôle
        de sortie en cours), le texte n'est jamais conservé : `retiree` (contenu vide, motif retenu) si un `retrait` était déjà
        reçu, sinon `interrompue` avec un contenu VIDE. Seul un Stop PENDANT la génération garde le texte partiel."""
        if self._reprise is not None:  # Stop après un premier refus : retirée, rien du texte n'est conservé
            await self._ecrire_retrait_de_reprise(self._motif_de_reprise(texte), self._panne_de_reprise)
            return
        if self._retrait_retenu is not None:
            await self._finaliser("retiree", "", None, None, None, False, self._retrait_retenu)
            return
        if self._controle_en_cours:
            await self._finaliser("interrompue", "")
            return
        if self._fuit(_sans_nul("".join(texte))):
            await self._finaliser("retiree", "", None, None, None, False, MOTIF_NON_CONFORME)
            return
        partiel = self._normaliser_complement(_texte_sans_source(texte))
        if self._normalise_fuit(partiel):
            await self._finaliser("retiree", "", None, None, None, False, MOTIF_NON_CONFORME)
            return
        await self._finaliser("interrompue", partiel)

    def _motif_de_reprise(self, texte: list[str]) -> str:
        """Motif d'une reprise sans `fin` : `contenu_non_conforme` si le texte partiel fuit, sinon le motif déjà reçu."""
        if self._fuit(_sans_nul("".join(texte))):
            return MOTIF_NON_CONFORME
        return self._retrait_retenu or MOTIF_SOURCES

    async def _ecrire_retrait_de_reprise(self, motif: str, panne: bool) -> str:
        """Écriture `retiree` (contenu vide, sans Source) d'une Réponse refusée dont la reprise n'a pas abouti à un `fin`."""
        reprise = self._reprise or RepriseGeneration()
        return await self._finaliser(
            "retiree",
            "",
            reprise.decision,
            "ok" if reprise.decision is not None else None,
            None,
            reprise.web_non_consulte,
            motif,
            False,
            panne,
        )

    async def _retirer_apres_refus(self, texte: list[str]) -> list[str]:
        """Échec (délai global, panne) après un premier refus : écriture `retiree`, puis les trames `retrait` et `fin` ;
        écriture impossible : la trame `erreur` correspondante, jamais `fin`."""
        reprise = self._reprise or RepriseGeneration()
        motif = self._motif_de_reprise(texte)
        resultat = await self._ecrire_retrait_de_reprise(motif, True)
        if resultat != ECRITE:
            return [sse.trame("erreur", _erreur_de_finalisation(resultat))]
        message_id = self._demande.message_assistant_id
        retrait = RetraitEvenement(message_id=message_id, motif=motif)
        fin = FinEvenement(
            message_id=message_id,
            statut="retiree",
            decision=reprise.decision,
            issue="ok",
            web_non_consulte=reprise.web_non_consulte,
            sujet_sensible=False,
        )
        return [sse.trame("retrait", charge(retrait)), sse.trame("fin", charge(fin, exclude_none=False))]

    async def _controle(self) -> dict | None:
        """Charge `erreur` si le compte, la Session ou la session d'authentification n'est plus valide (AR-31), sinon `None`.
        Le contrôle s'exécute dans une tâche protégée : une annulation du flux pendant le contrôle ne l'interrompt pas (son
        résultat reste lisible, voir `_trames`)."""
        if self._verificateur is None:
            return None
        self._tache_controle = asyncio.ensure_future(self._verificateur())
        return await asyncio.shield(self._tache_controle)

    async def _apres_echec(self, panne: dict) -> None:
        """Écriture après un échec de vérification : RIEN pour `COMPTE_DESACTIVE` et `SESSION_SUPPRIMEE` (le compte ou la
        Session n'existe plus ou n'est plus accessible). Pour `CONNEXION_EXPIREE` le compte et la Session existent encore :
        la réponse passe en `erreur` SANS texte, pour que « Renvoyer » ne soit pas bloqué pendant 5 minutes."""
        if panne == ERREUR_CONNEXION_EXPIREE:
            await self._finaliser("erreur", "")

    async def _trames(self) -> AsyncIterator[str]:
        self._demarre = True
        prochaine_verification = time.monotonic() + self._delai_verification
        texte: list[str] = []
        file: asyncio.Queue = asyncio.Queue(TAILLE_FILE)
        producteur = asyncio.create_task(_produire(self._pipeline, self._demande, file, self._delai_max))
        finalisation_lancee = False  # vrai dès qu'une finalisation terminale est demandée (jamais écrasée ensuite)
        production: ProductionSources | None = None  # événement interne `citations` du pipeline (story 3.8)
        retrait: tuple[str, str] | None = None  # `retrait` du pipeline retenu jusqu'à l'écriture : (trame, motif)
        try:
            while True:
                attente = self._delai_maintien
                if self._verificateur is not None:
                    if time.monotonic() >= prochaine_verification:
                        # Toutes les 10 s : un échec arrête la génération (le producteur est annulé plus bas : plus aucun
                        # appel au modèle) et n'écrit RIEN (ni texte partiel ni message d'erreur, AR-31).
                        prochaine_verification = time.monotonic() + self._delai_verification
                        panne_verification = await self._controle()
                        if panne_verification is not None:
                            finalisation_lancee = True
                            await self._apres_echec(panne_verification)
                            yield sse.trame("erreur", panne_verification)
                            return
                    attente = min(attente, max(prochaine_verification - time.monotonic(), 0.001))
                try:
                    element = await asyncio.wait_for(file.get(), attente)
                except TimeoutError:
                    if self._verificateur is not None and time.monotonic() >= prochaine_verification:
                        continue  # échéance de vérification, pas un maintien de connexion
                    yield sse.COMMENTAIRE_MAINTIEN
                    continue
                if isinstance(element, _FinDeFlux):
                    panne = element.panne or ERREUR_PANNE  # sans `fin` ni `erreur` préalable : message en erreur
                    panne_verification = await self._controle()  # avant l'écriture finale (AR-31)
                    finalisation_lancee = True
                    if panne_verification is not None:
                        await self._apres_echec(panne_verification)  # rien d'écrit (sauf CONNEXION_EXPIREE : `erreur` vide)
                        yield sse.trame("erreur", panne_verification)
                        return
                    if self._reprise is not None:  # échec fermé après un premier refus
                        for trame_retrait in await self._retirer_apres_refus(texte):
                            yield trame_retrait
                        return
                    resultat = await self._finaliser("erreur", self._texte_sur(texte), panne=True)  # story 6.1 : compté
                    yield sse.trame("erreur", ERREUR_SESSION_SUPPRIMEE if resultat == SUPPRIMEE else panne)
                    return
                evenement: EvenementSSE = element
                if evenement.nom == "citations":  # interne : jamais émis dans le flux, écrit à `fin`
                    if isinstance(evenement.interne, ProductionSources):
                        production = evenement.interne
                    continue
                try:
                    trame = sse.trame(evenement.nom, evenement.donnees)  # sérialisation AVANT toute finalisation
                    if evenement.nom == "jeton":
                        texte.append(str(evenement.donnees.get("texte", "")))
                except Exception as exc:
                    journal.error("Événement non sérialisable : %s", type(exc).__name__)
                    finalisation_lancee = True
                    if self._reprise is not None:
                        for trame_retrait in await self._retirer_apres_refus(texte):
                            yield trame_retrait
                        return
                    await self._finaliser("erreur", self._texte_sur(texte), panne=True)  # story 6.1 : compté
                    yield sse.trame("erreur", ERREUR_PANNE)
                    return
                if isinstance(evenement.interne, ModeComplement):
                    self._mode_complement = evenement.interne
                if evenement.nom == "etape" and evenement.donnees.get("etape") == "reprise":
                    # Premier refus : le texte refusé et ses Sources sont oubliés AVANT que le client n'en soit informé.
                    texte.clear()
                    production = None
                    self._reprise = (
                        evenement.interne if isinstance(evenement.interne, RepriseGeneration) else RepriseGeneration()
                    )
                    self._retrait_retenu = MOTIF_SOURCES
                    self._controle_en_cours = True
                if evenement.nom == "etape" and evenement.donnees.get("etape") == "verification":
                    self._controle_en_cours = True  # génération terminée : le texte reçu n'est plus persistable tel quel
                if evenement.nom == "retrait":
                    # Stories 5.6 et 5.7 : `retrait` n'est émis qu'APRÈS l'écriture réussie de la Réponse `retiree` (avec `fin`).
                    motif = evenement.donnees.get("motif")
                    retrait = (trame, motif if motif in sessions_service.MOTIFS_RETRAIT else MOTIF_NON_CONFORME)
                    self._retrait_retenu = retrait[1]
                    self._panne_de_reprise = isinstance(evenement.interne, PanneDeReprise)
                    self._controle_en_cours = True
                    continue
                if evenement.nom == "fin":
                    # `decision` et `issue` de `fin` (story 3.7) sont écrites avec le texte et le statut.
                    # Le texte enregistré est celui du pipeline (marqueurs `[n]` invalides retirés) quand il l'a produit.
                    if retrait is not None or evenement.donnees.get("statut") == "retiree":
                        # Réponse retirée : texte VIDÉ, motif écrit, Sources conservées (masquées), décision et issue du pipeline.
                        self._fin_en_attente = (
                            "retiree",
                            "",
                            evenement.donnees.get("decision"),
                            evenement.donnees.get("issue"),
                            production,
                            bool(evenement.donnees.get("web_non_consulte", False)),
                            retrait[1] if retrait is not None else MOTIF_NON_CONFORME,
                            False,  # story 5.5 : jamais de drapeau sur une Réponse retirée
                            self._panne_de_reprise,
                        )
                    else:
                        decision = evenement.donnees.get("decision")
                        self._fin_en_attente = (
                            "ok",
                            _sans_nul(production.texte if production is not None else "".join(texte)),
                            decision,
                            # Sans décision (conversation, story 9.1), `issue` n'est pas écrite (contrainte de la migration 0012).
                            evenement.donnees.get("issue") if decision is not None else None,
                            production,
                            bool(evenement.donnees.get("web_non_consulte", False)),
                            None,
                            bool(evenement.donnees.get("sujet_sensible", False)),  # story 5.5 : écrit avec le texte et le statut
                        )
                    panne_verification = await self._controle()  # avant l'écriture finale (AR-31) ; annulable sans dégrader `fin`
                    finalisation_lancee = True
                    arguments_fin, self._fin_en_attente = self._fin_en_attente, None
                    if panne_verification is not None:
                        await self._apres_echec(panne_verification)  # ni texte ni statut écrits (sauf `erreur` vide)
                        yield sse.trame("erreur", panne_verification)
                        return
                    resultat = await self._finaliser(*arguments_fin)
                    if resultat != ECRITE:  # jamais `sources` ni `fin` si le statut n'est pas écrit
                        yield sse.trame("erreur", _erreur_de_finalisation(resultat))
                        return
                    if arguments_fin[0] == "retiree" and retrait is not None:
                        yield retrait[0]  # `retrait` puis `fin`, jamais de `sources` pour une Réponse retirée
                    if self._sources_ecrites:  # `sources` AVANT `fin` : cours et web SÉPARÉS (story 3.11)
                        yield sse.trame(
                            "sources",
                            charge(
                                SourcesEvenement(
                                    message_id=self._demande.message_assistant_id,
                                    cours=[source for source in self._sources_ecrites if source.type != "web"],
                                    web=[source for source in self._sources_ecrites if source.type == "web"],
                                )
                            ),
                        )
                elif evenement.nom == "erreur":
                    panne_verification = await self._controle()  # avant l'écriture finale (AR-31)
                    finalisation_lancee = True
                    # Compteur `erreur` (story 6.1) : une panne du pipeline est comptée par `_ecrire` (`panne=True`) UNE fois, après
                    # l'écriture de la Réponse `erreur`, hors transaction métier ; ni Stop volontaire, ni `COMPTE_DESACTIVE`,
                    # ni `SESSION_SUPPRIMEE`, ni refus ou retrait (aucun de ces chemins ne passe par ici avec `panne`).
                    if panne_verification is not None:
                        await self._apres_echec(panne_verification)
                        trame = sse.trame("erreur", panne_verification)  # rien d'écrit (sauf CONNEXION_EXPIREE : `erreur` vide)
                    elif self._reprise is not None and evenement.donnees.get("code") == "IA_CREDIT_EPUISE":
                        # Crédit épuisé pendant la reprise : la Réponse refusée est écrite `retiree` (vide, comptée en panne)
                        # comme pour toute panne de reprise, mais l'Étudiant reçoit le code durable plutôt qu'un retrait.
                        resultat = await self._ecrire_retrait_de_reprise(self._motif_de_reprise(texte), True)
                        if resultat != ECRITE:
                            trame = sse.trame("erreur", _erreur_de_finalisation(resultat))
                    elif self._reprise is not None:
                        for trame_retrait in await self._retirer_apres_refus(texte):
                            yield trame_retrait
                        return
                    elif await self._finaliser("erreur", self._texte_sur(texte), panne=True) == SUPPRIMEE:
                        trame = sse.trame("erreur", ERREUR_SESSION_SUPPRIMEE)  # rien écrit : la Session n'existe plus
                yield trame
                if evenement.nom in ("fin", "erreur"):
                    return
        except (asyncio.CancelledError, GeneratorExit):
            # Client coupé (annulation) ou générateur abandonné : on ne `yield` plus, on finalise seulement.
            if not finalisation_lancee:
                finalisation_lancee = True
                if self._fin_en_attente is not None:
                    # Annulation PENDANT le contrôle final : la réponse est complète, elle ne devient pas `interrompue`.
                    # Le contrôle (tâche protégée) est mené à son terme : succès = `ok` comme prévu, échec = règle de l'échec.
                    panne = None
                    try:
                        panne = await asyncio.shield(self._tache_controle) if self._tache_controle is not None else None
                    except Exception as exc:
                        journal.error("Contrôle final en échec : %s", type(exc).__name__)
                    arguments_fin, self._fin_en_attente = self._fin_en_attente, None
                    if panne is None:
                        await self._finaliser(*arguments_fin)  # écrite malgré la coupure du client (suites dans `_ecrire`)
                    else:
                        await self._apres_echec(panne)
                else:
                    await self._interrompre(texte)
            raise
        finally:
            producteur.cancel()
            await asyncio.gather(producteur, return_exceptions=True)

    async def garantir(self) -> None:
        """Appelée en `finally` par la réponse HTTP : ferme le générateur (finalise `interrompue` s'il était en cours)
        ou, s'il n'a jamais démarré (coupure avant la première itération), finalise `interrompue` directement."""
        # Une finalisation lancée pendant une annulation (portée anyio) doit être menée à son terme.
        await asyncio.gather(*self._taches, return_exceptions=True)
        if not self._demarre:
            self._demarre = True
            await self._finaliser("interrompue", "")
            await self.trames.aclose()
            return
        try:
            await self.trames.aclose()
        except RuntimeError:  # déjà en cours d'exécution : il se finalise lui-même
            pass
        await asyncio.gather(*self._taches, return_exceptions=True)
        self._lancer_resume()

    def _lancer_resume(self) -> None:
        """Story 4.3 : appel UNIQUE de `sessions.service.planifier_resume`, en tâche d'arrière-plan, seulement après l'écriture
        d'une Réponse `ok` (jamais pour `retiree`, `interrompue` ou `erreur`). Ni attendu ni propagé : une erreur est journalisée
        par son type, jamais par un texte."""
        if not self._resume_a_planifier:
            return
        self._resume_a_planifier = False
        tache = asyncio.ensure_future(
            sessions_service.planifier_resume(
                self._demande.session_id,
                self._demande.proprietaire_id,
                pool=self._pool,
                llm=self._llm_resume,
                parametres=self._parametres_resume,
            )
        )
        _TACHES_DE_FOND.add(tache)  # référence forte : la boucle ne garde que des références faibles
        tache.add_done_callback(_taches_terminee)
