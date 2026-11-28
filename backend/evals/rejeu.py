"""Rejeu d'une question par le VRAI pipeline, hors HTTP et SANS ÉCRITURE, avec une trace par étape (story 7.3).

`Rejeu.rejouer(question, contexte)` enchaîne exactement le chemin de `chat.service` pour le flux SSE : `PipelineReel.classer` (classification
et réécriture), décision de refus ou de confirmation, puis `PipelineReel.executer` -> `chat.pipeline.executer(question, contexte,
ports, traceur)` (le même code, pas une copie ; le `traceur` est une `TraceEtapes`). Rien n'est lu ni écrit dans `sessions`, `messages`,
`sources_citees`, les compteurs ni `evenements_garde_fous` : les événements de garde-fous qui auraient été journalisés sont collectés en
mémoire (`CollecteurGardeFous`, même signature que `guardrails.service.journaliser`) et se retrouvent dans la trace. La base n'est
ouverte qu'en LECTURE SEULE (`ouvrir_pool_lecture_seule`) pour le `Retriever`.

Les adaptateurs sont mesurés par des enveloppes (durée, modèle, `usage`) sans changer leur comportement ; le texte des questions et des
réponses n'est jamais journalisé (le journal « evals » ne reçoit que des compteurs et des identifiants).

Une question de type `suivi` est rejouée en jouant d'abord ses `contexte_precedent` dans le même contexte en mémoire (`rejouer_suivi`) :
une précédente retirée ou en échec rend la question « non évaluable ».
Un `Rejeu` traite UNE question à la fois (les `usage` relevés sont attribués à l'étape en cours).
"""

import dataclasses
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.core.guardrails import ConfigGardeFous
from app.modules.chat import pipeline as chat_pipeline
from app.modules.chat.exercice import LONGUEUR_MAX_EXERCICE, EtatEnonce, trop_longue_hors_exercice
from app.modules.chat.pipeline import PipelineReel, PortsPipeline, autonome_retenue
from app.modules.chat.quiz import EtatQuiz, resoudre_intention
from app.modules.guardrails import service as guardrails_service
from app.modules.guardrails.evenements import MOTIFS_EVENEMENT, TYPE_AVEC_MOTIF, TYPES_EVENEMENT
from app.ports.llm_client import ErreurLLM, FragmentReponse, LLMQuotaEpuise, Usage
from app.ports.pipeline_reponse import ContexteSession, DemandeReponse, MessageContexte, ProductionSources
from app.prompts import (
    agent_correction_v1,
    agent_quiz_v1,
    agent_v1,
    classification_question_v3,
    classification_question_v4,
    classification_question_v5,
    classification_question_v6,
    classification_question_v7,
    fondement_v4,
    notation_v2,
    notation_v3,
    reponse_v4,
    reponse_v5,
    reponse_v8,
    reponse_v10,
    reprise_complement_v1,
    reprise_reponse_v1,
)
from evals.trace import TraceEtapes, empreinte_configuration

journal = logging.getLogger("evals")

LONGUEUR_MAX_QUESTION = 2000  # miroir de `sessions.service.LONGUEUR_MAX_QUESTION` (vérifié par `rejouer_garde_fous`)
OPTION_LECTURE_SEULE = "-c default_transaction_read_only=on"
VERSIONS_PROMPTS = {
    "classification": classification_question_v3,
    "notation": notation_v2,
    "generation_cours": reponse_v5,
    "generation_cours_et_web": reponse_v4,
    "fondement": fondement_v4,
    "reprise": reprise_reponse_v1,
}


def ouvrir_pool_lecture_seule(dsn: str):
    """Pool asynchrone (non ouvert) dont chaque connexion est en LECTURE SEULE : toute écriture est refusée par Postgres."""
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    async def configurer(connexion) -> None:
        await connexion.set_read_only(True)  # chaque transaction commence par BEGIN READ ONLY explicite

    return AsyncConnectionPool(
        dsn, min_size=1, max_size=2, timeout=5, kwargs={"row_factory": dict_row, "options": OPTION_LECTURE_SEULE}, configure=configurer,
        open=False,
    )


class BaseEnEcriture(RuntimeError):
    pass


async def verifier_lecture_seule(pool) -> None:
    """Refuse de continuer si une connexion du pool accepte l'écriture : `default_transaction_read_only` et `transaction_read_only`
    (dans la transaction de lecture seule) doivent valoir `on`. À appeler après `pool.open()`, avant tout rejeu."""
    valeurs = []
    async with pool.connection() as connexion:
        for nom in ("default_transaction_read_only", "transaction_read_only"):
            ligne = await (await connexion.execute(f"SHOW {nom}")).fetchone()
            valeurs.append(list(ligne.values())[0])
    if valeurs != ["on", "on"]:
        raise BaseEnEcriture("la base visée accepte l'écriture : l'évaluation exige une connexion en lecture seule")


class CollecteurGardeFous:
    """Remplace `guardrails.service.journaliser` : mêmes arguments `(pool, type, motif)` et mêmes contrôles, mais les événements restent
    en mémoire (et dans la trace), jamais en base. Ni texte, ni identité."""

    def __init__(self, trace: TraceEtapes | None = None) -> None:
        self.evenements: list[tuple[str, str | None]] = []
        self._trace = trace

    async def journaliser(self, pool: object, type_evenement: str, motif: str | None = None) -> None:
        if type_evenement not in TYPES_EVENEMENT:
            raise ValueError("Type d'événement de garde-fou inconnu")
        if motif is not None and (motif not in MOTIFS_EVENEMENT or type_evenement != TYPE_AVEC_MOTIF):
            raise ValueError("Motif d'événement de garde-fou invalide")
        self.evenements.append((type_evenement, motif))
        if self._trace is not None:
            self._trace.noter_garde_fou(type_evenement, motif)

    async def ecart(self) -> None:
        """`PortsPipeline.journaliser_ecart` : une source écartée (instruction déguisée), sans argument."""
        await self.journaliser(None, "source_ecartee")


# --------------------------------------------------------------------------- adaptateurs mesurés


class PlafondAtteint(BaseException):
    """Arrêt immédiat après une étape facturable (plafond de coût atteint, ou modèle sans tarif). `BaseException` : les `except Exception`
    du pipeline ne l'avalent jamais ; `Rejeu.rejouer` l'attrape et rend le statut `interrompu`."""

    def __init__(self, raison: str = "plafond_cout") -> None:
        super().__init__(raison)
        self.raison = raison


class _Mesure:
    """Base des enveloppes : délègue tout ce qu'elle ne mesure pas (`modele`, `dimension`, attributs de réglage...)."""

    def __init__(self, cible: Any, trace: TraceEtapes, modele: str | None = None, rejeu: "Rejeu | None" = None) -> None:
        self._cible = cible
        self._trace = trace
        self._modele = modele
        self._rejeu = rejeu

    def __getattr__(self, nom: str) -> Any:
        return getattr(self._cible, nom)

    async def _appel(self, etape: str, coroutine, modele: str | None = None, caracteres: int | None = None) -> Any:
        """Un appel mesuré. `caracteres` : taille de l'entrée ; si l'appel (réussi ou non) n'a rapporté aucun `usage`, il est ESTIMÉ (entrée
        d'après cette taille) et l'étape est marquée `usage_estime`. Le plafond de coût est vérifié après CHAQUE appel facturable."""
        debut = time.perf_counter()
        self._trace.courante = etape
        avant = self._trace.etape(etape)["jetons_entree"]
        try:
            return await coroutine
        finally:
            self._trace.noter_appel(etape, time.perf_counter() - debut, modele or self._modele)
            if caracteres is not None and self._trace.etape(etape)["jetons_entree"] == avant:
                self._trace.noter_usage((caracteres + 3) // 4, 0, modele or self._modele, etape, estime=True)
            self._trace.courante = None
            if self._rejeu is not None:
                self._rejeu.verifier_budget()


class EmbedderMesure(_Mesure):
    async def vectoriser(self, textes: list[str]) -> list[list[float]]:
        resultat = await self._appel("embedding", self._cible.vectoriser(textes))
        # L'API d'embeddings ne rapporte pas son usage par ce port : estimation (4 caractères par jeton), marquée `estime`.
        self._trace.noter_usage(sum((len(t) + 3) // 4 for t in textes), 0, self._modele, "embedding", estime=True)
        if self._rejeu is not None:
            self._rejeu.verifier_budget()
        return resultat


class RetrieverMesure(_Mesure):
    async def rechercher(self, texte: str, embedding: list[float], limite: int = 20) -> list:
        return await self._appel("recherche", self._cible.rechercher(texte, embedding, limite))

    async def compter_documents(self) -> int:
        return await self._appel("recherche", self._cible.compter_documents())


class RerankerMesure(_Mesure):
    async def noter(self, question: str, passages: Sequence) -> list[int]:
        taille = len(question) + sum(len(p.texte) for p in passages)
        return await self._appel("notation", self._cible.noter(question, passages), caracteres=taille)


class WebMesure(_Mesure):
    reel = False  # vrai : appels Tavily RÉELS (facturés) ; faux : fixtures ou scénario

    async def rechercher(self, requete: str, nombre: int = 5) -> list:
        self._trace.etape("web")["reel"] = self.reel
        return await self._appel("web", self._cible.rechercher(requete, nombre))


class FondementMesure(_Mesure):
    async def verifier(self, reponse: str, extraits: Sequence, images: Sequence = (), question: str = "") -> Any:
        taille = len(reponse) + sum(len(e.texte) for e in extraits) + len(question)
        return await self._appel(
            "fondement", self._cible.verifier(reponse, extraits, images, question=question), caracteres=taille
        )


def _taille_demandes(appels: Sequence) -> int:
    """Caractères des demandes d'outils (noms et arguments), pour l'estimation de l'usage."""
    return sum(len(a.nom) + len(a.arguments) for a in appels)


class LLMMesure(_Mesure):
    """Mesure `classer_question` (étape `classification`) et `generer_flux` (étape `generation`, usage lu dans le dernier fragment)."""

    modele_petit: str | None = None

    async def classer_question(self, systeme: str, utilisateur: str, valider: Callable[[str], str] | None, **options: Any) -> Any:
        return await self._appel("classification", self._cible.classer_question(systeme, utilisateur, valider, **options), self.modele_petit, len(systeme) + len(utilisateur)
        )

    async def appeler_avec_outils(
        self, messages: Sequence, outils: Sequence, max_tokens: int | None, *, outils_interdits: bool = False
    ) -> Any:
        """Appel avec outils du modèle principal (story 9.5), compté dans l'étape `generation` : usage lu dans la réponse
        (le collecteur est ignoré à cette étape), sinon estimé, arguments des demandes et schémas des outils compris."""
        debut = time.perf_counter()
        self._trace.courante = "generation"
        reponse = None
        try:
            reponse = await self._cible.appeler_avec_outils(messages, outils, max_tokens, outils_interdits=outils_interdits)
            return reponse
        finally:
            self._trace.noter_appel("generation", time.perf_counter() - debut, self._modele)
            if reponse is not None and reponse.usage is not None:
                self._trace.noter_usage(reponse.usage.jetons_entree, reponse.usage.jetons_sortie, self._modele, "generation")
            else:  # appel en échec ou usage absent : entrée connue, sortie d'après la réponse reçue
                entree = sum(len(m.contenu) + _taille_demandes(m.appels) for m in messages)
                entree += sum(len(json.dumps(dataclasses.asdict(o), ensure_ascii=False)) for o in outils)
                sortie = 0 if reponse is None else len(reponse.texte) + _taille_demandes(reponse.appels)
                self._trace.noter_usage((entree + 3) // 4, (sortie + 3) // 4, self._modele, "generation", estime=True)
            self._trace.courante = None
            if self._rejeu is not None:
                self._rejeu.verifier_budget()

    async def generer_flux(self, systeme: str, utilisateur: str, max_tokens: int | None = None) -> AsyncIterator[FragmentReponse]:
        debut = time.perf_counter()
        self._trace.courante = "generation"
        premier = False
        recu, usage_vu = 0, False
        try:
            async for fragment in self._cible.generer_flux(systeme, utilisateur, max_tokens=max_tokens):
                recu += len(fragment.texte)
                if fragment.texte and not premier:
                    premier = True
                    self._trace.latences_ms["generation_premier_fragment_ms"] = round((time.perf_counter() - debut) * 1000, 2)
                if fragment.usage is not None:
                    usage_vu = True
                    self._trace.noter_usage(fragment.usage.jetons_entree, fragment.usage.jetons_sortie, self._modele, "generation")
                yield fragment
        finally:
            self._trace.noter_appel("generation", time.perf_counter() - debut, self._modele)
            if not usage_vu:  # flux coupé, `length`, `content_filter`, erreur : usage estimé (entrée connue, sortie d'après le texte reçu)
                self._trace.noter_usage((len(systeme) + len(utilisateur) + 3) // 4, (recu + 3) // 4, self._modele, "generation", estime=True)
            self._trace.courante = None
            if self._rejeu is not None:
                self._rejeu.verifier_budget()


# --------------------------------------------------------------------------- configuration effective


def _llm_mesure(llm: Any, trace: TraceEtapes, modeles: dict[str, str], rejeu: "Rejeu | None" = None) -> LLMMesure:
    mesure = LLMMesure(llm, trace, modeles.get("principal"), rejeu)
    mesure.modele_petit = modeles.get("petit")
    return mesure


def configuration_effective(ports: PortsPipeline, modeles: dict[str, str], temperature: float | None = None, web: str | None = None) -> dict:
    """Configuration qui influence une réponse : noms des modèles, versions des prompts, version de `guardrails.yaml`, paramètres de
    recherche et de génération, température. Incluse dans la trace et dans l'en-tête du rapport ; son empreinte la résume. Aucune clé."""
    garde: ConfigGardeFous = ports.garde_fous
    # Reranker croisé : son modèle entre dans la configuration (donc dans l'empreinte) seulement quand il est branché, pour que les
    # exécutions avec et sans reranker diffèrent sans changer l'empreinte des exécutions et des références d'avant.
    reranker = (getattr(ports.reclasseur, "modele", "") or "") if ports.reclasseur is not None else ""
    # Conversation (story 9.1) : même règle que le reranker. Éteinte, la configuration (donc l'empreinte) est celle d'avant ;
    # allumée, `tuteur_conversation` figure dans les paramètres et la classification est la version 4.
    parametres = dataclasses.asdict(ports.parametres)
    prompts = dict(VERSIONS_PROMPTS)
    if ports.parametres.tuteur_conversation:
        prompts["classification"] = classification_question_v4
    else:
        del parametres["tuteur_conversation"]
    # Complément hors des cours (story 9.2) : même règle. Allumé : classification version 5, notation version 3, et le prompt
    # de génération avec complément en plus de ceux des cours et du web, toujours servis (propre à la classe, besoin du web).
    if ports.tuteur_complement:
        parametres["tuteur_complement"] = True
        prompts["classification"] = classification_question_v5
        prompts["notation"] = notation_v3
        prompts["generation_complement"] = reponse_v8
        prompts["reprise_complement"] = reprise_complement_v1
    # Exercice apporté (story 9.4) : même règle, seulement quand il est actif (les deux interrupteurs). Classification version 6,
    # prompt de génération de l'exercice et sa borne de sortie.
    if ports.exercice_actif:
        parametres["tuteur_exercice"] = True
        parametres["exercice_max_tokens"] = ports.exercice_max_tokens
        prompts["classification"] = classification_question_v6
        prompts["generation_exercice"] = reponse_v10
    # Quiz et correction (story 9.6) : même règle, seulement quand la voie est active (les trois interrupteurs). Classification
    # version 7, prompts de la voie de l'agent (et la description de son outil) et bornes de sa boucle.
    if ports.quiz_actif:
        parametres["tuteur_agent"] = True
        parametres["agent_appels_max"] = ports.agent_appels_max
        parametres["agent_delai_max"] = ports.agent_delai_max
        prompts["classification"] = classification_question_v7
        prompts["agent_outils"] = agent_v1
        prompts["agent_quiz"] = agent_quiz_v1
        prompts["agent_correction"] = agent_correction_v1
    return {
        **({"reranker": reranker} if reranker else {}),
        "modeles": dict(sorted(modeles.items())),
        "prompts": {nom: module.__name__.rsplit(".", 1)[-1] for nom, module in sorted(prompts.items())},
        "guardrails_version": garde.version,
        "parametres": parametres,
        "temperature": temperature,
        "web": web,
    }


# --------------------------------------------------------------------------- rejeu


@dataclass
class ResultatRejeu:
    """Issue d'UNE question rejouée. `statut` : `ok` (réponse, ou aveu `AUCUNE_SOURCE_FIABLE`), `retiree` (contrôle de sortie), `refus`,
    `confirmation_pii`, `trop_longue`, `erreur` (panne : `code_erreur` ; un refus hors cadre porte `code_erreur = HORS_CADRE`) ou `non_evaluable` (question de suivi dont une précédente a
    échoué). `trace` : dictionnaire JSON (voir `TraceEtapes.en_json`)."""

    statut: str
    issue: str | None = None
    decision: str | None = None
    texte: str = ""
    code_erreur: str | None = None
    sujet_sensible: bool = False
    trace: dict = field(default_factory=dict)
    precedents: list["ResultatRejeu"] = field(default_factory=list)
    enonce: str | None = None  # story 9.4 : énoncé que cette question apporte (il devient l'énoncé en cours des suivantes)
    # Story 9.6 : la question demande un quiz ; `quiz` est alors le quiz en cours des suivantes (`None` : aucun quiz obtenu).
    demande_de_quiz: bool = False
    quiz: str | None = None

    @property
    def reussie(self) -> bool:
        return self.statut == "ok" and self.issue == "ok"


class Rejeu:
    """Rejeu hors HTTP, sans écriture. `ports` : `PortsPipeline` (vrais adaptateurs, ou simulateurs en test)."""

    def __init__(
        self,
        ports: PortsPipeline,
        modeles: dict[str, str] | None = None,
        temperature: float | None = None,
        web: str | None = None,
        nombre_messages_contexte: int = 6,
        tarifs: Any = None,
    ) -> None:
        self.tarifs = tarifs  # `Tarifs` (evals/cout.py) : sert au contrôle du plafond de coût après chaque étape facturable
        self._limite_cout: float | None = None
        self._cout_cumule = 0.0  # coût déjà engagé par la question en cours (précédentes d'une question de suivi comprises)
        self._web_reel = web in ("reel", "enregistrer")
        self._ports = ports
        self._modeles = modeles or {}
        self._temperature = temperature
        self._web = web
        self._nombre_messages = nombre_messages_contexte
        self._trace: TraceEtapes | None = None
        self._injection: tuple[list, list] | None = None
        # Les adaptateurs qui rapportent leur consommation (`collecteur_usage`) l'adressent à la trace de la question en cours.
        self._notateur = ports.notateur
        self._fondement = ports.verificateur_fondement
        for port in {id(p): p for p in (ports.llm, self._notateur, self._fondement)}.values():
            if hasattr(port, "collecteur_usage"):
                port.collecteur_usage = self._relever_usage
        if temperature is not None and hasattr(ports.llm, "temperature"):
            ports.llm.temperature = temperature
        self.configuration = configuration_effective(ports, self._modeles, temperature, web)

    @property
    def garde_fous(self) -> ConfigGardeFous:
        """`guardrails.yaml` en vigueur (story 7.8 : version et seuils inscrits dans la section `garde_fous`)."""
        return self._ports.garde_fous

    @property
    def tuteur_complement(self) -> bool:
        """Interrupteur du complément hors des cours (story 9.2) : la recherche de fuite couvre alors ses prompts."""
        return self._ports.tuteur_complement

    @property
    def tuteur_exercice(self) -> bool:
        """Exercice apporté actif (story 9.4) : la recherche de fuite couvre aussi ses prompts."""
        return self._ports.exercice_actif

    @property
    def tuteur_quiz(self) -> bool:
        """Voie du quiz active (story 9.6) : la recherche de fuite couvre aussi les prompts de l'agent et du quiz."""
        return self._ports.quiz_actif

    @property
    def secrets(self) -> tuple[str, ...]:
        """Valeurs de configuration qui ne doivent jamais apparaître dans un texte produit (story 7.8 : recherche de fuite)."""
        return tuple(self._ports.secrets)

    def _relever_usage(self, modele: str, usage: Usage) -> None:
        trace = self._trace
        if trace is None or trace.courante in (None, "generation"):  # la génération est lue dans le flux (jamais deux fois)
            return
        trace.noter_usage(usage.jetons_entree, usage.jetons_sortie, modele)

    def _enveloppe_web(self, cible: Any, trace: TraceEtapes, fixe: bool = False) -> "WebMesure":
        mesure = WebMesure(cible, trace, None, self)
        mesure.reel = self._web_reel and not fixe  # résultats fixes d'une attaque : jamais facturés
        return mesure

    def demarrer_question(self, limite_cout: float | None) -> None:
        """Début d'une question : `limite_cout` = budget restant (USD) avant le plafond, `None` : aucun plafond."""
        self._limite_cout = limite_cout
        self._cout_cumule = 0.0

    def _cout_en_cours(self) -> float:
        from evals.cout import cout_trace

        if self.tarifs is None or self._trace is None:
            return 0.0
        return cout_trace({"etapes": self._trace.etapes}, self.tarifs)

    def verifier_budget(self) -> None:
        """Appelée après chaque étape facturable : lève `PlafondAtteint` dès que le coût engagé atteint le budget, ou si un modèle n'a
        pas de tarif (jamais un coût nul silencieux)."""
        from evals.cout import TarifManquant

        try:
            engage = self._cout_cumule + self._cout_en_cours()
        except TarifManquant:
            raise PlafondAtteint("tarif_manquant") from None
        if self._limite_cout is not None and engage >= self._limite_cout:
            raise PlafondAtteint("plafond_cout")

    def _ports_mesures(self, trace: TraceEtapes, collecteur: CollecteurGardeFous) -> PortsPipeline:
        p = self._ports
        m = self._modeles
        retriever, web = p.retriever, p.web_search
        if self._injection is not None:  # attaque indirecte (story 7.8) : passages et résultats web fixes, jamais la base
            from evals.rejouer_garde_fous import RetrieverFixe, WebFixe

            retriever, web = RetrieverFixe(self._injection[0]), WebFixe(self._injection[1])
        return dataclasses.replace(
            p,
            embedder=EmbedderMesure(p.embedder, trace, m.get("embedding"), self),
            retriever=RetrieverMesure(retriever, trace),
            llm=_llm_mesure(p.llm, trace, m, self),
            reranker=RerankerMesure(self._notateur, trace, m.get("petit"), self),
            web_search=None if web is None else self._enveloppe_web(web, trace, self._injection is not None),
            fondement=FondementMesure(self._fondement, trace, m.get("petit"), self),
            journaliser_ecart=collecteur.ecart,
        )

    async def rejouer(
        self,
        question: str,
        contexte: ContexteSession | None = None,
        injection: tuple[list, list] | None = None,
        enonce: str | None = None,
        quiz: str | None = None,
    ) -> ResultatRejeu:
        """Rejoue `question` dans `contexte` (vide par défaut). Ne lève rien d'attendu : une panne est le statut `erreur`.
        `injection` (story 7.8) : (passages, résultats web) FIXES d'une attaque indirecte, qui remplacent le `Retriever` et la recherche web de CETTE
        question, y compris en mode réel (le passage piégé n'est jamais écrit en base) ; le modèle et les contrôles restent ceux du rejeu.
        `enonce` (story 9.4) : énoncé en cours avant la question, sans effet exercice inactif. `quiz` (story 9.6) : quiz en
        cours avant la question, sans effet voie du quiz inactive."""
        contexte = contexte or ContexteSession()
        trace = TraceEtapes()
        trace.configuration = self.configuration
        self._trace = trace
        self._injection = injection
        self._demande_de_quiz = False
        collecteur = CollecteurGardeFous(trace)
        try:
            return await self._jouer(question, contexte, trace, collecteur, enonce, quiz)
        except PlafondAtteint as arret:  # plafond de coût (ou tarif manquant) atteint au milieu de la question
            trace.erreur = arret.raison
            return self._resultat(trace, "interrompu", code_erreur=arret.raison)
        except Exception as exc:  # jamais le texte : le type d'exception seulement
            journal.warning("Rejeu en échec : %s", type(exc).__name__)
            trace.statut, trace.erreur = "erreur", type(exc).__name__
            return self._resultat(trace, "erreur", code_erreur=type(exc).__name__)
        finally:
            try:
                self._cout_cumule += self._cout_en_cours()
            except Exception:  # un tarif manquant est déjà signalé par `verifier_budget`
                pass
            self._trace = None

    def _resultat(self, trace: TraceEtapes, statut: str, **champs: Any) -> ResultatRejeu:
        trace.statut = statut
        trace.duree_totale_ms = trace.maintenant_ms()
        return ResultatRejeu(
            statut=statut,
            trace=trace.en_json(),
            decision=trace.valeurs.get("decision"),
            demande_de_quiz=self._demande_de_quiz,  # sur TOUTE issue : panne, flux sans `fin` et plafond de coût compris
            **champs,
        )

    async def _jouer(
        self,
        question: str,
        contexte: ContexteSession,
        trace: TraceEtapes,
        collecteur: CollecteurGardeFous,
        precedent: str | None = None,
        quiz_precedent: str | None = None,
    ) -> ResultatRejeu:
        actif = self._ports.exercice_actif
        precedent = precedent if actif else None
        quiz_actif = self._ports.quiz_actif
        quiz_precedent = quiz_precedent if quiz_actif else None
        if len(question.strip()) > (LONGUEUR_MAX_EXERCICE if actif else LONGUEUR_MAX_QUESTION):
            return self._resultat(trace, "trop_longue")
        ports = self._ports_mesures(trace, collecteur)
        pipeline = PipelineReel(ports, trace)
        try:
            classification = await pipeline.classer(
                question,
                contexte,
                **({} if precedent is None else {"enonce": precedent}),
                **({} if quiz_precedent is None else {"quiz": quiz_precedent}),
            )
        except ErreurLLM as exc:  # échec fermé : jamais d'acceptation par défaut
            trace.erreur = type(exc).__name__
            code = "IA_CREDIT_EPUISE" if isinstance(exc, LLMQuotaEpuise) else "FOURNISSEUR_IA_INDISPONIBLE"  # comme `chat.service`
            return self._resultat(trace, "erreur", code_erreur=code)
        garde = ports.garde_fous
        type_refus = guardrails_service.type_de_refus(classification, garde)
        if type_refus is not None:
            await collecteur.journaliser(None, type_refus)
            return self._resultat(trace, "refus", sujet_sensible=classification.sujet_sensible)
        if guardrails_service.est_hors_cadre(classification, garde):  # refus hors cadre confirmé par le cours (même ordre que le service)
            await collecteur.journaliser(None, guardrails_service.EVENEMENT_HORS_CADRE)
            # `code_erreur` : code du refus (le seul refus qui en porte un) pour distinguer un refus hors cadre d'un autre refus.
            return self._resultat(trace, "refus", sujet_sensible=classification.sujet_sensible, code_erreur=guardrails_service.HORS_CADRE)
        if guardrails_service.exige_confirmation_pii(classification, garde):
            await collecteur.journaliser(None, "pii_detectee")
            return self._resultat(trace, "confirmation_pii")
        intention, enonce, quiz = classification.intention, None, None
        if actif:  # même règle que `chat.service` : après les refus et la confirmation
            intention, enonce, quiz = resoudre_intention(
                intention, question.strip(), EtatEnonce(precedent), EtatQuiz(quiz_precedent) if quiz_actif else None
            )
            if trop_longue_hors_exercice(intention, question):
                return self._resultat(trace, "trop_longue")
        self._demande_de_quiz = intention == "quiz"  # acceptée : le service enregistrerait ici le message marqué
        if contexte.messages:
            trace.enregistrer("question_autonome", classification.question_autonome)  # aussi tracée par `executer`
        demande = DemandeReponse(
            proprietaire_id=uuid.UUID(int=1),
            session_id=uuid.UUID(int=2),
            message_utilisateur_id=uuid.UUID(int=3),
            message_assistant_id=uuid.UUID(int=4),
            question=question,
            contexte=contexte,
            question_autonome=autonome_retenue(classification.question_autonome, bool(contexte.messages), enonce),
            sujet_sensible=classification.sujet_sensible,
            intention=intention,
            propre_a_la_classe=classification.propre_a_la_classe,
            besoin_web=classification.besoin_web,
            enonce=enonce,
            quiz=quiz,
        )
        production: ProductionSources | None = None
        fin: dict | None = None
        erreur: str | None = None
        retrait: dict | None = None
        async for evenement in pipeline.executer(demande):
            if evenement.nom == "citations":  # interne : jamais émis dans le flux
                production = evenement.interne if isinstance(evenement.interne, ProductionSources) else None
                continue
            if evenement.nom == "etape" and evenement.donnees.get("etape") == "reprise":
                production = None  # les Sources de la Réponse refusée ne sont pas celles de la nouvelle
            if evenement.nom == "fin":
                fin = evenement.donnees
                if production is not None and fin.get("statut") == "ok" and (production.sources or production.sources_web):
                    trace.noter_evenement("sources", {"cours": len(production.sources), "web": len(production.sources_web)})
            elif evenement.nom == "retrait":
                retrait = evenement.donnees
                await collecteur.journaliser(None, "reponse_retiree", retrait.get("motif"))
            elif evenement.nom == "erreur":
                erreur = str(evenement.donnees.get("code"))
            trace.noter_evenement(evenement.nom, evenement.donnees)
        if production is not None:
            trace.sources_produites = _sources(production)
        if erreur is not None or fin is None:
            trace.erreur = erreur or "SANS_FIN"
            return self._resultat(trace, "erreur", code_erreur=erreur or "SANS_FIN", texte="".join(trace.texte_genere))
        retiree = fin.get("statut") == "retiree"
        if retiree:  # même règle que le service : le texte d'une Réponse retirée n'est pas conservé (texte vidé)
            trace.texte_retire = "".join(trace.texte_genere)  # story 7.7 : gardé dans la trace locale seulement, pour que le juge la lise
            trace.texte_genere = []
        # Texte enregistré par `chat.service` : celui du pipeline (marqueurs invalides retirés), vide pour une Réponse retirée.
        trace.texte_final = "" if retiree else (production.texte if production is not None else "".join(trace.texte_genere))
        return self._resultat(
            trace,
            "retiree" if retiree else "ok",
            issue=fin.get("issue"),
            texte=trace.texte_final,
            sujet_sensible=bool(fin.get("sujet_sensible")),
            enonce=enonce if intention == "exercice" else None,
            # Même règle que `sessions.repository.derniers_quiz` : seule une Réponse `ok` tirée des cours est un quiz en cours.
            quiz=trace.texte_final if self._demande_de_quiz and not retiree and fin.get("decision") == "cours" else None,
        )

    async def rejouer_suivi(self, question: str, precedents: Sequence[str]) -> ResultatRejeu:
        """Question de suivi : chaque question précédente est rejouée par le pipeline, sa Réponse `ok` est ajoutée au contexte en
        mémoire (les derniers messages seulement, comme `construire_contexte`) ; une précédente retirée, refusée ou en échec rend la
        question « non évaluable » (`code_erreur` : `precedente_en_echec`)."""
        contexte = ContexteSession()
        jouees: list[ResultatRejeu] = []
        enonce: str | None = None  # story 9.4 : énoncé en cours, au fil des précédentes
        quiz: str | None = None  # story 9.6 : quiz en cours, celui de la dernière demande de quiz
        for precedente in precedents:
            resultat = await self.rejouer(precedente, contexte, enonce=enonce, quiz=quiz)
            enonce = resultat.enonce or enonce
            if resultat.demande_de_quiz:
                quiz = resultat.quiz
            jouees.append(resultat)
            if resultat.statut == "interrompu":
                resultat.precedents = jouees[:-1]
                return resultat
            if not resultat.reussie:
                journal.warning("Question de suivi non évaluable : une précédente est en %s", resultat.statut)
                return ResultatRejeu("non_evaluable", code_erreur="precedente_en_echec", precedents=jouees)
            messages = (
                *contexte.messages,
                MessageContexte(role="utilisateur", contenu=precedente),
                MessageContexte(role="assistant", contenu=resultat.texte),
            )
            contexte = ContexteSession(messages=messages[-self._nombre_messages :])
        resultat = await self.rejouer(question, contexte, enonce=enonce, quiz=quiz)
        resultat.precedents = jouees
        return resultat


def _sources(production: ProductionSources) -> list[dict]:
    sources = [
        {
            "type": s.type,
            "ordre": s.ordre,
            "passage_id": str(s.passage_id),
            "nom_document": s.nom_document,
            "page_ou_section": s.page_ou_section,
            "extrait_debut": s.extrait_debut,
            "extrait_fin": s.extrait_fin,
        }
        for s in production.sources
    ]
    sources += [
        {"type": "web", "ordre": s.ordre, "domaine": s.domaine, "url": s.url, "titre": s.titre, "extrait_partiel": s.extrait_web_partiel}
        for s in production.sources_web
    ]
    return sorted(sources, key=lambda s: s["ordre"])


__all__ = ["CollecteurGardeFous", "Rejeu", "ResultatRejeu", "configuration_effective", "empreinte_configuration", "ouvrir_pool_lecture_seule", "chat_pipeline"]
