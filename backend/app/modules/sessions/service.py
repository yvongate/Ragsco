"""Logique du module sessions : création de Session, enregistrement d'une question, finalisation d'une réponse."""

import asyncio
import base64
import binascii
import datetime
import hashlib
import json
import logging
import re
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

import psycopg.errors
from psycopg import AsyncConnection
from pydantic import ValidationError

from app.core.errors import ErreurApplicative
from app.modules.admin import service as admin_service  # compteurs d'usage (story 6.1) : service, jamais le repository (AR-3)
from app.modules.admin.evenements import QUESTION, SESSION_CREEE
from app.modules.chat.blocs import blocs_de_resume  # blocs de données délimités et neutralisés (seul constructeur)
from app.modules.chat.citations import retirer_marqueurs
from app.modules.chat.exercice import EtatEnonce
from app.modules.chat.quiz import EtatQuiz
from app.modules.documents import service as documents_service  # lecture d'Extraits : jamais le repository (AR-3)
from app.modules.sessions import repository
from app.modules.sessions.schemas import SourceCitee
from app.ports.llm_client import LLMClient, LLMIndisponible, LLMQuotaEpuise, LLMRefusDefinitif, SortieNonConforme
from app.ports.pipeline_reponse import ContexteSession, MessageContexte, SourceProduite, SourceWebProduite
from app.prompts import resume_v1

journal = logging.getLogger("app.sessions")

LONGUEUR_MAX_QUESTION = 2000
LONGUEUR_TITRE = 60
LONGUEUR_TITRE_MAX = 80  # titre renommé par l'Étudiant (story 4.5), après normalisation
LONGUEUR_RECHERCHE_MAX = 100  # texte de la recherche (story 4.6), après retrait des espaces de bord
LONGUEUR_BRUTE_MAX = 8000  # au-delà, refus sans copie ni analyse (limite utile 2 000 ; au moins 4 fois la limite en vigueur)
STATUTS_FINAUX = frozenset({"ok", "retiree", "interrompue", "erreur"})
MOTIFS_RETRAIT = frozenset(
    {"sources_insuffisantes", "verification_indisponible", "contenu_non_conforme", "reponse_trop_longue"}
)  # migration 0022
# Couples (`messages.decision`, `messages.issue`) autorisés, comme le CHECK de la migration 0014 (story 3.11 : `web` avec
# résultats web donne `(web, ok)` ; `(web, AUCUNE_SOURCE_FIABLE)` reste l'aveu).
COUPLES_DECISION = frozenset(
    {(None, None), ("cours", "ok"), ("mixte", "ok"), ("web", "ok"), ("web", "AUCUNE_SOURCE_FIABLE")}
)
NOMBRE_MAX_SOURCES = 5  # passages numérotés dans le prompt de génération (story 3.8)
NOMBRE_MAX_SOURCES_WEB = 5  # résultats web numérotés à la suite des passages (story 3.11) : `ordre` jusqu'à 10
ORDRE_MAX = NOMBRE_MAX_SOURCES + NOMBRE_MAX_SOURCES_WEB
# `page_ou_section` est stocké sous la forme `p. 3` ou `p. 3, <section>` (story 3.8, `chat.citations.page_ou_section`).
MOTIF_PAGE = re.compile(r"p\. ([1-9][0-9]{0,5})(?:,.*)?", re.DOTALL)


def numero_de_page(page_ou_section: str | None) -> int | None:
    """Numéro de page lu dans la ligne `sources_citees` (jamais dans la requête) ; `None` si la valeur n'est pas une
    page numérique (section seule, vide, mal formée)."""
    trouve = MOTIF_PAGE.fullmatch(page_ou_section or "")  # fullmatch : `p. 3\n` n'est pas une page
    return int(trouve.group(1)) if trouve else None


def session_introuvable() -> ErreurApplicative:
    # Même corps pour une Session d'autrui, inconnue ou mal formée (jamais 403).
    return ErreurApplicative("SESSION_INTROUVABLE", "Session introuvable.", 404)


def lire_identifiant_session(valeur: str) -> uuid.UUID:
    """Identifiant de Session lu dans l'URL ; mal formé = `404 SESSION_INTROUVABLE` (jamais 422)."""
    try:
        return uuid.UUID(valeur)
    except ValueError:
        raise session_introuvable() from None


class MasquageRefuse(RuntimeError):
    """Le masquage de l'ancienne réponse a été refusé par la base (trigger de la migration 0015). Volontairement distinct des
    erreurs `psycopg` : `chat.service` ne doit pas y voir une erreur liée aux DONNÉES des Sources (repli « sans source »)."""


def message_introuvable() -> ErreurApplicative:
    # Message inconnu, d'une autre Session ou (évaluation) message de l'Étudiant : même corps, jamais de distinction.
    return ErreurApplicative("MESSAGE_INTROUVABLE", "Message introuvable.", 404)


def regeneration_impossible() -> ErreurApplicative:
    # Aussi utilisé comme « non évaluable » (réponse `en_generation` ou masquée) : le code est celui de l'AD-29 (story 3.12).
    return ErreurApplicative("REGENERATION_IMPOSSIBLE", "Action impossible sur ce message.", 409)


def lire_identifiant_message(valeur: str) -> uuid.UUID:
    """Identifiant de message lu dans l'URL ; mal formé = identifiant nul (aucun message ne le porte) : la requête
    répond alors comme pour un message inconnu, APRÈS le contrôle de la Session (`404 SESSION_INTROUVABLE` d'abord)."""
    try:
        return uuid.UUID(valeur)
    except ValueError:
        return uuid.UUID(int=0)


def _est_visible(caractere: str) -> bool:
    """Faux pour les espaces (Unicode compris), caractères de contrôle et de format (U+200B, U+FEFF, U+2060…)."""
    return unicodedata.category(caractere) not in ("Cc", "Cf", "Zs", "Zl", "Zp")


def question_trop_longue() -> ErreurApplicative:
    return ErreurApplicative("QUESTION_TROP_LONGUE", "Question trop longue.", 422)


def valider_question(contenu: str, longueur_max: int = LONGUEUR_MAX_QUESTION) -> str:
    """Texte à enregistrer (sans espaces de tête ni de queue) ; validation d'entrée seulement.

    Vide, blanc ou sans caractère visible (U+200B, U+FEFF, espaces Unicode…), ou contenant un caractère nul (refusé par Postgres) : `422 REQUETE_INVALIDE`.
    Plus de `longueur_max` caractères (après retrait des espaces de bord) : `422 QUESTION_TROP_LONGUE`. `longueur_max` vaut
    2 000, et 12 000 quand l'exercice apporté est actif (story 9.4 ; après le classement, un long message qui n'en est pas un est refusé).
    """
    if len(contenu) > max(LONGUEUR_BRUTE_MAX, 4 * longueur_max):
        raise question_trop_longue()
    texte = contenu.strip()
    if "\x00" in texte or not any(_est_visible(c) for c in texte):
        raise ErreurApplicative("REQUETE_INVALIDE", "Requête invalide.", 422)
    if len(texte) > longueur_max:
        raise question_trop_longue()
    return texte


def titre_depuis_question(texte: str) -> str:
    """Début de la question, 60 caractères au plus, coupé à un mot (espaces réduits ; coupe franche sans espace)."""
    propre = re.sub(r"\s+", " ", texte).strip()
    if len(propre) <= LONGUEUR_TITRE:
        return propre
    coupe = propre[:LONGUEUR_TITRE]
    if propre[LONGUEUR_TITRE] != " " and " " in coupe:
        coupe = coupe.rsplit(" ", 1)[0]
    return coupe.rstrip()


async def creer_session(connexion: AsyncConnection, proprietaire_id: uuid.UUID) -> dict:
    """Crée une Session vide ; le propriétaire vient toujours du jeton, jamais du corps."""
    # Aucun événement statistique ici : `session_creee` se compte à la première question (voir
    # `enregistrer_question`), une Session vide n'est pas comptée.
    return await repository.creer_session(connexion, proprietaire_id)


def encoder_curseur(maj_le: datetime.datetime, session_id: uuid.UUID) -> str:
    """Curseur opaque de la liste des sessions : `(maj_le, id)` encodé (base64 URL, sans bourrage)."""
    brut = json.dumps([maj_le.isoformat(), str(session_id)], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(brut).decode().rstrip("=")


def decoder_curseur(curseur: str) -> tuple[datetime.datetime, uuid.UUID]:
    """Inverse de `encoder_curseur` ; toute valeur invalide donne `422 REQUETE_INVALIDE` (détail jamais renvoyé)."""
    try:
        if len(curseur) > 200 or not curseur.isascii():
            raise ValueError
        brut = base64.urlsafe_b64decode(curseur + "=" * (-len(curseur) % 4))
        maj, identifiant = json.loads(brut)
        instant = datetime.datetime.fromisoformat(maj)
        if not isinstance(maj, str) or instant.tzinfo is None:
            raise ValueError
        return instant, uuid.UUID(identifiant)
    except (ValueError, TypeError, binascii.Error, AttributeError):
        raise ErreurApplicative("REQUETE_INVALIDE", "Requête invalide.", 422) from None


async def lister_sessions(
    connexion: AsyncConnection, proprietaire_id: uuid.UUID, limite: int, curseur: str | None
) -> dict:
    """Page des sessions de l'appelant (story 4.1) : `{items, next_cursor}`, `next_cursor` nul à la dernière page."""
    apres = decoder_curseur(curseur) if curseur else None
    lignes = await repository.lister_sessions(connexion, proprietaire_id, limite + 1, apres)
    page = lignes[:limite]
    suivant = encoder_curseur(page[-1]["maj_le"], page[-1]["id"]) if len(lignes) > limite else None
    return {"items": page, "next_cursor": suivant}


_BLANCS_INVISIBLES = frozenset("ㅤ⠀ᅟᅠﾠ᠎")  # remplisseurs Hangul, motif braille vide, etc.
_LIAISONS = frozenset("‌‍")  # ZWNJ et ZWJ : conservés (écritures et emoji composés), jamais seuls


def _caractere_visible_titre(caractere: str) -> bool:
    return (
        caractere not in _BLANCS_INVISIBLES
        and caractere not in _LIAISONS
        and unicodedata.category(caractere) not in {"Cc", "Cf", "Cs", "Zs", "Zl", "Zp"}
    )


def normaliser_titre(titre: str) -> str:
    """Titre renommé (story 4.5) : retours à la ligne, tabulations et espaces multiples réduits à un espace, caractères de
    contrôle et invisibles (catégories `Cc` et `Cf` : U+200B, U+2060, U+202E, BEL, ESC, DEL, remplisseurs U+3164 et
    U+2800…) retirés, espaces de bord retirés ; 1 à 80 caractères (comptés par caractère Unicode) dont au moins un visible,
    sinon `422 REQUETE_INVALIDE` (`details.champ = "titre"`). Aucun contrôle de contenu (garde-fous) ici."""
    propre = re.sub(r"\s+", " ", titre)
    propre = "".join(
        c for c in propre if c in _LIAISONS or (c not in _BLANCS_INVISIBLES and unicodedata.category(c) not in {"Cc", "Cf"})
    )
    propre = re.sub(r"\s+", " ", propre).strip()
    if not any(_caractere_visible_titre(c) for c in propre) or len(propre) > LONGUEUR_TITRE_MAX or "\x00" in propre:
        raise ErreurApplicative("REQUETE_INVALIDE", "Requête invalide.", 422, details={"champ": "titre"})
    return propre


async def renommer_session(
    connexion: AsyncConnection, proprietaire_id: uuid.UUID, session_id: uuid.UUID, titre: str
) -> dict:
    """Renomme la Session de l'appelant (story 4.5) ; `maj_le` n'est pas modifié, aucune écriture si le titre est inchangé.
    Session d'autrui, inconnue : `404 SESSION_INTROUVABLE`. Le titre n'est jamais journalisé."""
    normalise = normaliser_titre(titre)
    ligne = await repository.renommer_session(connexion, session_id, proprietaire_id, normalise)
    if ligne is None:
        raise session_introuvable()
    return ligne


async def supprimer_session(connexion: AsyncConnection, proprietaire_id: uuid.UUID, session_id: uuid.UUID) -> None:
    """Supprime la Session de l'appelant et tout ce qu'elle porte (story 4.7), en une instruction. Session d'autrui, inconnue
    ou déjà supprimée : `404 SESSION_INTROUVABLE` (un second appel donne donc 404). Aucun compteur n'est modifié ; ni titre ni
    contenu n'est journalisé."""
    if not await repository.supprimer_session(connexion, session_id, proprietaire_id):
        raise session_introuvable()


async def supprimer_toutes_les_sessions(
    proprietaire_id: uuid.UUID,
    transaction: AsyncConnection | None = None,
    *,
    pool=None,
    sel: str = "",
) -> int:
    """Supprime TOUTES les Sessions du propriétaire (story 4.8) et renvoie leur nombre ; brique de la suppression de compte
    (story 8.1). Avec `transaction` (unité de travail ouverte par l'appelant), la suppression s'y déroule et c'est
    l'appelant qui valide ou annule ; sans elle, `pool` est obligatoire et une transaction propre est ouverte puis validée.
    Limite documentée : une Session créée par le propriétaire après le début de la transaction peut survivre.
    Événement `historique_supprime` : identifiant du compte pseudonymisé (`sel`) et nombre seulement, jamais de contenu."""
    if transaction is not None:
        supprimees = await repository.supprimer_sessions_du_proprietaire(transaction, proprietaire_id)
    else:
        if pool is None:
            raise ValueError("pool requis sans unité de travail")
        async with pool.connection() as connexion:
            async with connexion.transaction():
                supprimees = await repository.supprimer_sessions_du_proprietaire(connexion, proprietaire_id)
    journal.info("historique_supprime compte=%s supprimees=%d", _pseudonyme(proprietaire_id, sel), supprimees)
    return supprimees


def motif_sous_chaine(texte: str) -> str:
    """Motif `LIKE` de recherche par sous-chaîne : `%`, `_` et l'antislash du texte sont échappés (clause `ESCAPE` du SQL)."""
    echappe = texte.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{echappe}%"


def recherche_sans_terme(texte: str) -> bool:
    """Vrai si le texte ne peut rien trouver et ne doit pas interroger la base : uniquement des signes ou l'opérateur `OR`
    (majuscule, isolé), ou uniquement des termes négatifs (`-mot`, `-"deux mots"`) dont la requête plein texte parcourrait tout
    l'index. Un « or » minuscule ou un titre contenant « or » restent des termes ordinaires."""
    sans_negatifs = re.sub(r'(?<!\S)-"[^"]*"?', " ", texte)
    sans_negatifs = re.sub(r"(?<!\S)-\S+", " ", sans_negatifs)
    return not [m for m in re.findall(r"[^\W_]+", sans_negatifs) if m != "OR"]


async def rechercher_sessions(
    connexion: AsyncConnection, proprietaire_id: uuid.UUID, texte: str, limite: int, curseur: str | None
) -> dict:
    """Story 4.6 : page des sessions de l'appelant dont le titre ou un message `ok` correspond à `texte` (déjà débarrassé de
    ses espaces de bord, non vide). `texte` n'est jamais journalisé ; seul le nombre de résultats peut l'être (niveau debug)."""
    if len(texte) > LONGUEUR_RECHERCHE_MAX or "\x00" in texte:
        raise ErreurApplicative("REQUETE_INVALIDE", "Requête invalide.", 422)
    apres = decoder_curseur(curseur) if curseur else None
    if recherche_sans_terme(texte):
        return {"items": [], "next_cursor": None}
    lignes = await repository.rechercher_sessions(
        connexion, proprietaire_id, texte, motif_sous_chaine(texte), limite + 1, apres
    )
    page = lignes[:limite]
    journal.debug("Recherche de sessions : %d résultat(s)", len(page))
    suivant = encoder_curseur(page[-1]["maj_le"], page[-1]["id"]) if len(lignes) > limite else None
    return {"items": page, "next_cursor": suivant}


async def construire_contexte(
    connexion: AsyncConnection,
    proprietaire_id: uuid.UUID,
    session_id: uuid.UUID,
    nombre: int = 6,
    avant_message_id: uuid.UUID | None = None,
) -> ContexteSession:
    """`ContexteSession` immuable, construit UNE fois par question (story 3.6) : les `nombre` derniers messages `ok`
    de la Session de l'appelant, chronologiques ; `retiree`, `interrompue`, `erreur` et `en_generation` sont exclus
    AVANT de compter. Ni passage ni contenu web. Aucun message d'une autre Session : la requête est bornée à la Session et
    au propriétaire ; Session d'autrui ou inconnue : `404`.

    Story 4.4 : `resume` (résumé glissant de la Session, nul sans résumé) est lu dans la MÊME instruction SQL que les messages :
    résumé et messages viennent d'un seul instantané. RÈGLE DE L'AD-16 appliquée telle quelle : le contexte est « résumé jusqu'à
    la borne B + les `nombre` derniers messages `ok` ». Les messages postérieurs à `B` mais antérieurs à la fenêtre (au plus
    `RESUME_SEUIL - 1 - RESUME_FENETRE` = 3 avec les réglages par défaut) ne figurent NI dans le résumé NI dans la fenêtre : ils ne
    sont repris qu'au résumé suivant. Aucun résumé d'une autre Session : la ligne lue est celle de la Session du propriétaire.

    Story 3.12 : les réponses `masquee` (remplacées par une régénération) sont exclues ; `avant_message_id` (régénération)
    arrête le contexte AVANT ce message (la question régénérée), donc sans elle ni la réponse remplacée.
    """
    lignes = await repository.derniers_messages_ok(connexion, session_id, proprietaire_id, nombre, avant_message_id)
    if lignes is None:
        raise session_introuvable()
    messages = []
    for ligne in lignes:
        try:
            messages.append(MessageContexte(role=ligne["role"], contenu=ligne["contenu"]))
        except ValidationError as exc:  # ligne inattendue : ignorée, jamais de valeur dans le journal
            journal.error("Message ignoré du contexte de Session : %s", type(exc).__name__)
    resume = lignes[0].get("resume") if lignes else None
    return ContexteSession(messages=tuple(messages), resume=resume if resume and resume.strip() else None)


async def etat_enonce(
    connexion: AsyncConnection,
    proprietaire_id: uuid.UUID,
    session_id: uuid.UUID,
    question_id: uuid.UUID | None = None,
) -> EtatEnonce:
    """Story 9.4 (interrupteur actif seulement : lit la colonne de la migration 0028) : énoncé en cours avant la question
    traitée, et si cette question, déjà écrite (`question_id`, relance et régénération), est elle-même un énoncé."""
    lignes = await repository.derniers_enonces(connexion, session_id, proprietaire_id, question_id)
    est_enonce = bool(question_id is not None and lignes and lignes[0]["id"] == question_id)
    if est_enonce:
        lignes = lignes[1:]
    return EtatEnonce(lignes[0]["contenu"] if lignes else None, est_enonce)


async def etat_quiz(
    connexion: AsyncConnection,
    proprietaire_id: uuid.UUID,
    session_id: uuid.UUID,
    question_id: uuid.UUID | None = None,
) -> EtatQuiz:
    """Story 9.6 (voie du quiz active seulement : lit la colonne de la migration 0029) : quiz en cours avant la question
    traitée, et si cette question, déjà écrite (`question_id`, relance et régénération), est elle-même une demande de quiz. Le
    quiz en cours est la Réponse du DERNIER message `est_quiz` : sans elle il n'y en a pas, jamais celle d'un quiz plus ancien."""
    lignes = await repository.derniers_quiz(connexion, session_id, proprietaire_id, question_id)
    est_quiz = bool(question_id is not None and lignes and lignes[0]["id"] == question_id)
    if est_quiz:
        lignes = lignes[1:]
    return EtatQuiz(lignes[0]["quiz"] if lignes else None, est_quiz)


async def reclasser_generations_expirees(
    connexion: AsyncConnection, proprietaire_id: uuid.UUID, session_id: uuid.UUID, delai_secondes: float
) -> int:
    """Story 3.13 (AR-27) : réponses `en_generation` de plus de `delai_secondes` (5 minutes, configuration) reclassées
    `erreur` pour CETTE Session de l'appelant (zéro ligne pour une Session supprimée ou d'autrui : jamais d'insertion).
    Appelée au début d'un `GET …/messages` et d'un `POST …/messages`, AVANT la règle du `409` d'un envoi simultané ; la
    Réponse apparaît alors comme une panne (« Renvoyer ») et le renvoi n'est plus bloqué. Aucun masquage : un message
    `erreur` ne remplace rien (l'ancienne réponse reste visible, comme à la story 3.12)."""
    reclasses = await repository.reclasser_generations_expirees(connexion, session_id, proprietaire_id, delai_secondes)
    if reclasses:
        journal.warning("Réponses en génération reclassées en erreur (Session) : %d", reclasses)
    return reclasses


async def compter_generations_en_cours(
    connexion: AsyncConnection, proprietaire_id: uuid.UUID, delai_secondes: float
) -> int:
    """Story 5.2 : flux en cours du propriétaire = ses messages `en_generation` plus récents que le délai d'abandon (5
    minutes, `generation_orpheline_secondes`) ; un message abandonné ne bloque jamais le compte, un flux terminé, interrompu
    ou en erreur a déjà quitté `en_generation`. Lecture seule, SEUL accès de `guardrails` et `chat` aux messages en cours (AR-3)."""
    return await repository.compter_generations_en_cours(connexion, proprietaire_id, delai_secondes)


class FluxSimultanesAtteints(Exception):
    """Le compte a déjà `flux_max` générations en cours : la réponse n'est pas créée (story 5.2)."""


async def exiger_place_de_flux(
    connexion: AsyncConnection, proprietaire_id: uuid.UUID, flux_max: int | None, delai_secondes: float | None
) -> None:
    """Contrôle ATOMIQUE de la limite de flux simultanés, dans la transaction qui crée la réponse `en_generation` : verrou
    consultatif du compte (`pg_advisory_xact_lock`) puis recomptage des réponses `en_generation` récentes du propriétaire ;
    `FluxSimultanesAtteints` si elles sont déjà `flux_max`. Dix `POST` parallèles dans dix Sessions ne peuvent donc pas
    contourner la limite. Sans `flux_max` : aucun contrôle (appels internes, tests)."""
    if flux_max is None or delai_secondes is None:
        return
    await repository.verrouiller_flux_du_compte(connexion, proprietaire_id)
    if await repository.compter_generations_en_cours(connexion, proprietaire_id, delai_secondes) >= flux_max:
        raise FluxSimultanesAtteints


@dataclass(frozen=True)
class EnvoiExamine:
    """Issue de l'examen d'un envoi : `nouveau` (aucune question ne porte ce `client_message_id`), `rejeu` (réponse `ok`
    stockée à rejouer sans appel au modèle) ou `relance` (nouvelle réponse pour la question existante, après `erreur`,
    `interrompue` ou `retiree`). `reponse_precedente_id` : dernière réponse visible de la question (`rejeu`, `relance`)."""

    genre: str
    question_id: uuid.UUID | None = None
    reponse_precedente_id: uuid.UUID | None = None
    ligne: dict | None = None  # ligne de `envoi_existant` : le rejeu est construit sur elle (même requête, même verrou)


async def examiner_envoi(
    connexion: AsyncConnection,
    proprietaire_id: uuid.UUID,
    session_id: uuid.UUID,
    client_message_id: uuid.UUID,
    texte: str,
) -> EnvoiExamine:
    """Lecture seule (story 3.13, remplace la règle `409` de la story 3.1) : que faire de cet envoi ? `texte` est la question
    déjà validée (`valider_question`, donc normalisée comme à l'enregistrement).

    `404 SESSION_INTROUVABLE` ; `client_message_id` inconnu dans la Session : `nouveau` (le même identifiant dans une AUTRE
    Session n'est jamais vu : l'unicité est par Session). Connu avec un contenu DIFFÉRENT : `422 REQUETE_INVALIDE`, sans effet.
    Réponse visible `en_generation` (donc de moins de 5 minutes : le reclassement précède) : `409 REQUETE_INVALIDE` sans
    seconde génération ; sinon une réponse `ok` visible gagne (même si une régénération a échoué après elle) : `rejeu` ;
    sinon (`erreur`, `interrompue`, `retiree`, ou aucune réponse) : `relance`, refusée en `409 REGENERATION_IMPOSSIBLE` si la
    question n'est pas la dernière de la Session (comme la régénération, story 3.12). Une réponse `retiree` ne déclenche
    JAMAIS le rejeu d'une réponse stockée (story 5.8)."""
    ligne = await repository.envoi_existant(connexion, session_id, proprietaire_id, client_message_id)
    if ligne is None:
        raise session_introuvable()
    if ligne["question_id"] is None:
        return EnvoiExamine("nouveau")
    if ligne["contenu"] != texte:
        raise ErreurApplicative("REQUETE_INVALIDE", "Identifiant déjà utilisé avec un autre contenu.", 422)
    statut = ligne["statut"]
    if statut == "en_generation":
        raise ErreurApplicative("REQUETE_INVALIDE", "Génération déjà en cours.", 409)
    if statut == "ok":
        return EnvoiExamine("rejeu", ligne["question_id"], ligne["reponse_id"], ligne)
    if not ligne["dernier"]:
        raise regeneration_impossible()
    return EnvoiExamine("relance", ligne["question_id"], ligne["reponse_id"], ligne)


@dataclass(frozen=True)
class QuestionEnregistree:
    message_utilisateur_id: uuid.UUID
    message_assistant_id: uuid.UUID
    contenu: str


async def enregistrer_question(
    connexion: AsyncConnection,
    proprietaire_id: uuid.UUID,
    session_id: uuid.UUID,
    client_message_id: uuid.UUID,
    contenu: str,
    longueur_max: int = LONGUEUR_MAX_QUESTION,
    est_enonce: bool = False,
    est_quiz: bool = False,
) -> QuestionEnregistree:
    """Valide puis crée, dans la transaction de `connexion`, la question et la réponse `en_generation`.

    Titre posé si absent, `maj_le` mis à jour. Session d'autrui ou inconnue : `404 SESSION_INTROUVABLE` ;
    `client_message_id` déjà reçu : `409 REQUETE_INVALIDE`. Toute erreur est levée avant la fin de la
    transaction de l'appelant, qui annule alors tout (aucune ligne, ni `maj_le`, ni titre).
    """
    texte = valider_question(contenu, longueur_max)
    if not await repository.toucher_session(
        connexion, session_id, proprietaire_id, titre_depuis_question(texte)
    ):
        raise session_introuvable()
    premiere_question = not await repository.session_a_une_question(connexion, session_id, proprietaire_id)  # Session verrouillée ci-dessus
    question_id = await repository.inserer_message_utilisateur(
        connexion, session_id, proprietaire_id, client_message_id, texte, est_enonce, est_quiz
    )
    if question_id is None:
        # Inatteignable via `enregistrer_envoi` (Session verrouillée, identifiant examiné) : filet de sécurité.
        raise ErreurApplicative("REQUETE_INVALIDE", "Message déjà reçu.", 409)
    reponse_id = await repository.inserer_message_assistant(
        connexion, session_id, proprietaire_id, question_id
    )
    if reponse_id is None:  # inatteignable : la Session vient d'être verrouillée par l'UPDATE ci-dessus
        raise session_introuvable()
    # POINT D'INSERTION UNIQUE des compteurs `question` et `session_creee` (story 6.1), dans cette transaction : `question` (avec
    # le `profil_id` du propriétaire) et, si la Session ne contenait aucun message `utilisateur`, `session_creee` (on compte les
    # Sessions qui reçoivent une première question, pas les Sessions vides). Atteint seulement pour un NOUVEAU `client_message_id`
    # accepté : rien n'est compté sur refus de garde-fou (422, avant), confirmation de données personnelles en attente, limite de
    # débit, rejeu (409 ou rejeu de la Réponse), « Renvoyer » (`enregistrer_envoi`, branche `relance`) ni régénération
    # (`enregistrer_regeneration`). Une erreur d'écriture annule toute la transaction (aucun message, aucun compteur).
    await admin_service.enregistrer_evenement(connexion, QUESTION, profil_id=proprietaire_id)
    if premiere_question:
        await admin_service.enregistrer_evenement(connexion, SESSION_CREEE)
    return QuestionEnregistree(question_id, reponse_id, texte)


@dataclass(frozen=True)
class EnvoiEnregistre:
    """`genre` : `nouveau`, `relance` (messages créés : `message_assistant_id` est la réponse `en_generation`) ou `rejeu`
    (rien créé : `message_assistant_id` est la réponse `ok` à rejouer)."""

    genre: str
    message_utilisateur_id: uuid.UUID
    message_assistant_id: uuid.UUID
    contenu: str
    rejeu: "ReponseRejouee | None" = None  # `rejeu` : la Réponse relue dans la même transaction (même verrou)


async def enregistrer_envoi(
    connexion: AsyncConnection,
    proprietaire_id: uuid.UUID,
    session_id: uuid.UUID,
    client_message_id: uuid.UUID,
    contenu: str,
    delai_reclassement: float,
    flux_max: int | None = None,
    longueur_max: int = LONGUEUR_MAX_QUESTION,
    est_enonce: bool = False,
    est_quiz: bool = False,
) -> EnvoiEnregistre:
    """Écriture d'un envoi (stories 3.1 et 3.13), dans la transaction de `connexion`, Session VERROUILLÉE : deux envois
    simultanés du même `client_message_id` s'exécutent l'un après l'autre et le second voit la génération du premier
    (`409`). Les contrôles de `examiner_envoi` sont refaits sous verrou, après un reclassement des réponses expirées.

    - `nouveau` : `enregistrer_question` (question, réponse `en_generation`, titre, `maj_le`) ;
    - `relance` : AUCUNE nouvelle question ni nouveau titre ; `maj_le` mis à jour ; NOUVELLE réponse `en_generation` liée à la
      question existante et à la dernière réponse visible (`remplace_message_id`) : sa finalisation `ok`, `retiree` ou
      `interrompue` masque toutes les réponses antérieures de la question dans la même transaction (hook `invalider_resume`
      compris), comme une régénération (story 3.12) ; l'ancienne réponse `erreur` reste visible tant que la nouvelle n'a pas abouti ;
    - `rejeu` : rien n'est écrit.

    Story 9.4 : `longueur_max` est la limite en vigueur ; `est_enonce` marque la NOUVELLE question comme énoncé (une relance
    garde ce qui est enregistré). Story 9.6 : `est_quiz` marque de même la NOUVELLE question comme demande de quiz.
    """
    texte = valider_question(contenu, longueur_max)
    if not await repository.verrouiller_session(connexion, session_id, proprietaire_id):
        raise session_introuvable()
    await reclasser_generations_expirees(connexion, proprietaire_id, session_id, delai_reclassement)
    examen = await examiner_envoi(connexion, proprietaire_id, session_id, client_message_id, texte)
    if examen.genre == "rejeu":
        rejeu = await lire_reponse_rejouee(connexion, proprietaire_id, session_id, examen.ligne)
        return EnvoiEnregistre("rejeu", examen.question_id, examen.reponse_precedente_id, texte, rejeu)
    await exiger_place_de_flux(connexion, proprietaire_id, flux_max, delai_reclassement)  # story 5.2 : atomique
    if examen.genre == "nouveau":
        question = await enregistrer_question(
            connexion, proprietaire_id, session_id, client_message_id, texte, longueur_max, est_enonce, est_quiz
        )
        return EnvoiEnregistre("nouveau", question.message_utilisateur_id, question.message_assistant_id, question.contenu)
    if not await repository.toucher_session_regeneree(connexion, session_id, proprietaire_id):
        raise session_introuvable()  # inatteignable : la Session vient d'être verrouillée
    if examen.reponse_precedente_id is None:  # question sans réponse visible : réponse ordinaire
        reponse_id = await repository.inserer_message_assistant(connexion, session_id, proprietaire_id, examen.question_id)
    else:
        reponse_id = await repository.inserer_message_assistant_regenere(
            connexion, session_id, proprietaire_id, examen.reponse_precedente_id
        )
    if reponse_id is None:  # inatteignable : la question vient d'être lue sous verrou
        raise session_introuvable()
    # « Renvoyer » n'est PAS une nouvelle question : aucun événement `question` ni `session_creee` (epic 6, story 6.1) ; le
    # point d'insertion de ces compteurs reste `enregistrer_question`. Le compteur `erreur` d'une panne (story 6.1) s'insère
    # dans `chat.service` (finalisation `erreur` d'une panne), jamais ici.
    return EnvoiEnregistre("relance", examen.question_id, reponse_id, texte)


@dataclass(frozen=True)
class ReponseRejouee:
    """Réponse `ok` stockée, relue pour un rejeu sans appel au modèle (story 3.13)."""

    message_id: uuid.UUID
    contenu: str
    decision: str | None
    issue: str | None
    web_non_consulte: bool
    sources: list[SourceCitee]
    sujet_sensible: bool = False  # story 5.5 : rejoué tel qu'enregistré


async def lire_reponse_rejouee(
    connexion: AsyncConnection, proprietaire_id: uuid.UUID, session_id: uuid.UUID, ligne: dict
) -> ReponseRejouee:
    """Réponse `ok` à rejouer, construite sur la ligne de `envoi_existant` (même requête que l'examen : aucun écart possible
    entre le critère de rejeu et la réponse rejouée) ; ses Sources sont lues avec le schéma de `GET …/messages`. Jamais
    appelée pour une réponse `retiree` (l'examen ne renvoie `rejeu` que pour une réponse `ok`)."""
    sources = await sources_du_message(connexion, proprietaire_id, session_id, ligne["reponse_id"])
    return ReponseRejouee(
        ligne["reponse_id"],
        ligne["reponse_contenu"] or "",
        ligne["decision"],
        ligne["issue"],
        bool(ligne["web_non_consulte"]),
        sources,
        bool(ligne["sujet_sensible"]),
    )


async def session_du_proprietaire(connexion: AsyncConnection, proprietaire_id: uuid.UUID, session_id: uuid.UUID) -> bool:
    """La Session existe-t-elle encore pour cet appelant ? (vérification périodique du flux, story 3.13)."""
    return await repository.session_du_proprietaire(connexion, session_id, proprietaire_id)


@dataclass(frozen=True)
class RegenerationPreparee:
    question_id: uuid.UUID
    question: str
    contexte: ContexteSession


@dataclass(frozen=True)
class RegenerationEnregistree:
    message_utilisateur_id: uuid.UUID
    message_assistant_id: uuid.UUID
    contenu: str


def _exiger_regenerable(ligne: dict | None) -> dict:
    """404 puis 409 de la régénération (story 3.12) sur la ligne de `message_assistant_pour_action`."""
    if ligne is None:
        raise session_introuvable()
    if ligne["id"] is None:
        raise message_introuvable()
    if (
        ligne["role"] != "assistant"
        or ligne["statut"] == "en_generation"
        or ligne["masquee"]
        or not ligne["dernier"]
        or ligne["regeneration_en_cours"]
    ):
        raise regeneration_impossible()
    return ligne


async def preparer_regeneration(
    connexion: AsyncConnection,
    proprietaire_id: uuid.UUID,
    session_id: uuid.UUID,
    message_id: uuid.UUID,
    nombre: int = 6,
) -> RegenerationPreparee:
    """Lecture seule, AVANT la réécriture (aucun verrou, aucune écriture) : contrôle que la réponse est régénérable
    (`404 SESSION_INTROUVABLE`, `404 MESSAGE_INTROUVABLE`, `409 REGENERATION_IMPOSSIBLE`) et construit le contexte arrêté
    à la question régénérée, sans la réponse remplacée. Le contrôle est refait avec verrou par `enregistrer_regeneration`."""
    ligne = _exiger_regenerable(
        await repository.message_assistant_pour_action(connexion, session_id, message_id, proprietaire_id)
    )
    contexte = await construire_contexte(connexion, proprietaire_id, session_id, nombre, ligne["question_id"])
    return RegenerationPreparee(ligne["question_id"], ligne["question"], contexte)


async def enregistrer_regeneration(
    connexion: AsyncConnection,
    proprietaire_id: uuid.UUID,
    session_id: uuid.UUID,
    message_id: uuid.UUID,
    flux_max: int | None = None,
    delai_flux: float | None = None,
) -> RegenerationEnregistree:
    """Crée, dans la transaction de `connexion`, la NOUVELLE réponse `en_generation` liée à l'ancienne par
    `remplace_message_id` et à la même question ; aucune ligne de question. La Session est verrouillée : deux appels
    simultanés s'exécutent l'un après l'autre et le second reçoit `409 REGENERATION_IMPOSSIBLE` (un seul message)."""
    ligne = _exiger_regenerable(
        await repository.message_assistant_pour_action(
            connexion, session_id, message_id, proprietaire_id, verrouiller=True
        )
    )
    await exiger_place_de_flux(connexion, proprietaire_id, flux_max, delai_flux)  # story 5.2 : atomique
    if not await repository.toucher_session_regeneree(connexion, session_id, proprietaire_id):
        raise session_introuvable()  # inatteignable : la Session vient d'être verrouillée
    nouveau_id = await repository.inserer_message_assistant_regenere(connexion, session_id, proprietaire_id, message_id)
    if nouveau_id is None:  # inatteignable : l'ancienne réponse vient d'être lue
        raise message_introuvable()
    # Une régénération ne compte PAS comme une question : aucun événement `question` ni `session_creee` (epic 6, story
    # 6.1 : `premiere_reponse_ok` reste faux). Le point d'insertion de ces compteurs est `enregistrer_question`.
    return RegenerationEnregistree(ligne["question_id"], nouveau_id, ligne["question"])


async def invalider_resume(connexion: AsyncConnection, session_id: uuid.UUID, proprietaire_id: uuid.UUID) -> bool:
    """Story 4.4 : invalide le résumé de la Session de l'appelant, dans la transaction de `connexion` : `resume` et
    `resume_jusqu_au_message_id` passent à NULL et `version_resume` est incrémentée (`UPDATE … WHERE id AND proprietaire_id`,
    aucune création de ligne). Un résumé en cours de production avec l'ancienne version ne s'écrira jamais (zéro ligne). N'est
    appelée que par `invalider_si_absorbe`, c'est-à-dire seulement quand un message couvert par le résumé est retiré. Vrai si la
    Session existe pour cet appelant."""
    return await repository.invalider_resume(connexion, session_id, proprietaire_id)


async def invalider_si_absorbe(
    connexion: AsyncConnection, session_id: uuid.UUID, proprietaire_id: uuid.UUID, message_ids: Sequence[uuid.UUID]
) -> bool:
    """POINT D'APPEL UNIQUE des transitions qui retirent un message de la conversation (story 4.4), à appeler dans la MÊME
    transaction que le changement : si l'un des `message_ids` est un message `ok` de rang inférieur ou égal à la borne du résumé
    (donc peut-être absorbé), `invalider_resume` est appelée ; sinon rien n'est écrit (message postérieur à la borne, réponse
    `erreur`, `retiree`, `interrompue` ou `en_generation` jamais absorbée). Le statut `ok` est lu AU MOMENT de l'appel : une
    transition qui change le statut d'un message `ok` (future story 5.8, `ok` -> `retiree`) appelle donc cette fonction AVANT de
    le changer. Un message masqué (régénération, renvoi) garde son statut : l'appel peut suivre le masquage. Vrai si le résumé a
    été invalidé."""
    if not message_ids or not await repository.messages_couverts_par_resume(connexion, session_id, proprietaire_id, message_ids):
        return False
    await invalider_resume(connexion, session_id, proprietaire_id)
    return True


async def evaluer_message(
    connexion: AsyncConnection,
    proprietaire_id: uuid.UUID,
    session_id: uuid.UUID,
    message_id: uuid.UUID,
    evaluation: str | None,
) -> dict:
    """Pose (`positive`, `negative`) ou retire (`None`) l'évaluation d'une réponse de la Session de l'appelant ; idempotent.

    `404 SESSION_INTROUVABLE` ; `404 MESSAGE_INTROUVABLE` (message inconnu, d'une autre Session ou question de l'Étudiant) ;
    `409 REGENERATION_IMPOSSIBLE` (seule une réponse `ok` non masquée est évaluable : `en_generation`, `retiree`, `interrompue`,
    `erreur` et masquée sont refusées ; une réponse remplacée n'est plus modifiable). Seule
    cette route lit l'évaluation (propriétaire) : aucune route d'administration ne la renvoie."""
    if evaluation not in (None, "positive", "negative"):
        raise ErreurApplicative("REQUETE_INVALIDE", "Requête invalide.", 422)
    ligne = await repository.message_assistant_pour_action(connexion, session_id, message_id, proprietaire_id)
    if ligne is None:
        raise session_introuvable()
    if ligne["id"] is None or ligne["role"] != "assistant":
        raise message_introuvable()
    if ligne["statut"] != "ok" or ligne["masquee"]:
        raise regeneration_impossible()
    if not await repository.ecrire_evaluation(connexion, session_id, message_id, proprietaire_id, evaluation):
        raise regeneration_impossible()  # masquée ou passée `en_generation` entre-temps
    return {"id": message_id, "evaluation": evaluation}


async def finaliser_message(
    connexion: AsyncConnection,
    proprietaire_id: uuid.UUID,
    message_id: uuid.UUID,
    statut: str,
    contenu: str,
    decision: str | None = None,
    issue: str | None = None,
    sources: Sequence[SourceProduite] = (),
    web_non_consulte: bool = False,
    sources_web: Sequence[SourceWebProduite] = (),
    motif_retrait: str | None = None,
    sujet_sensible: bool = False,
) -> repository.Finalisation:
    """Passe le message assistant de `en_generation` à un statut final, avec son texte, sa décision, son issue
    (story 3.7 : `decision` cours|mixte|web, `issue` ok|AUCUNE_SOURCE_FIABLE ; nuls sans décision) ET ses Sources citées
    (story 3.8), dans la transaction de `connexion` : tout est écrit ou rien (c'est la fonction `enregistrer_message_avec_
    sources` de l'AC, `finaliser_message` étendu).

    Faux si le message n'est plus `en_generation` ou n'appartient pas à l'appelant (rien n'est écrit, aucune Source).
    `decision` et `issue` ne s'écrivent qu'avec le statut `ok` ou `retiree` (valeur inconnue : `ValueError`, rien n'est
    écrit). `sources` : statut `ok` et décision `cours` ou `mixte` seulement, au plus 5, `ordre` distincts de 1 à 5,
    types `cours` ou `visuel` ; sinon `ValueError`. Story 3.11 : `sources_web` (Sources web, `ordre` de 1 à 10 distincts
    des `ordre` des cours, au plus 5) : statut `ok` et décision `mixte` ou `web` avec issue `ok` seulement ; `web_non_consulte`
    : réponse `ok` ou `retiree`, `mixte` / `ok` ou `web` / `AUCUNE_SOURCE_FIABLE` seulement (comme le CHECK de la migration
    0014), jamais avec des Sources web ; sinon `ValueError`. Un échec d'écriture d'une Source lève l'erreur de base :
    l'appelant annule la transaction (aucun texte ni statut écrit).

    Story 5.6 : une Réponse `retiree` est écrite par `chat.service` avec un `contenu` VIDE (le texte retiré n'est ni conservé ni réinjecté), son
    `motif_retrait` (`sources_insuffisantes`, `verification_indisponible` ou `contenu_non_conforme`, migration 0022 ; nul
    pour tout autre statut, `ValueError` sinon) et, quand il y en a, ses Sources de cours et web, conservées en base mais
    jamais renvoyées (`GET …/messages` ne lit les Sources que des réponses `ok`).

    Story 5.5 : `sujet_sensible` (drapeau de la classification de la question, migration 0023) s'écrit avec le texte et le
    statut, dans la même transaction ; vrai seulement pour le statut `ok` (`ValueError` sinon : une Réponse `retiree`,
    `interrompue` ou `erreur` est écrite à faux, pas de Réponse à qualifier).

    Story 6.1 : renvoie une `Finalisation` (vraie si la Réponse est écrite) dont `premiere_reponse_ok` est calculé dans la même
    transaction (statut `ok` et aucune autre Réponse `ok` pour ce message utilisateur) ; `chat.service` s'en sert pour compter
    `question_matiere` et `document_cite`. Cette fonction ne compte rien elle-même (l'écriture des Sources ne compte rien).
    """
    if statut not in STATUTS_FINAUX:
        raise ValueError("statut de finalisation invalide")
    if (decision, issue) not in COUPLES_DECISION:
        raise ValueError("couple décision / issue invalide")
    if (decision is not None or issue is not None) and statut not in ("ok", "retiree"):
        raise ValueError("décision réservée aux réponses finalisées")
    if motif_retrait is not None and (statut != "retiree" or motif_retrait not in MOTIFS_RETRAIT):
        raise ValueError("motif de retrait invalide")
    if statut == "retiree" and contenu:
        raise ValueError("le texte d'une réponse retirée n'est jamais conservé")
    if sujet_sensible and statut != "ok":
        raise ValueError("sujet sensible réservé aux réponses ok")
    sources = tuple(sources)
    sources_web = tuple(sources_web)
    if web_non_consulte:
        if statut not in ("ok", "retiree") or (decision, issue) not in (("mixte", "ok"), ("web", "AUCUNE_SOURCE_FIABLE")):
            raise ValueError("web non consulté incohérent avec la décision")
        if sources_web:
            raise ValueError("sources web impossibles quand le web n'a pas été consulté")
    if sources:
        if statut not in ("ok", "retiree") or decision not in ("cours", "mixte"):
            raise ValueError("sources réservées à une réponse ok ou retiree de décision cours ou mixte")
        if len(sources) > NOMBRE_MAX_SOURCES or any(not 1 <= s.ordre <= NOMBRE_MAX_SOURCES for s in sources):
            raise ValueError("sources en trop ou ordre invalide")
        if any(s.type not in ("cours", "visuel") for s in sources):
            raise ValueError("source invalide")
    if sources_web:
        if statut not in ("ok", "retiree") or decision not in ("mixte", "web") or issue != "ok":
            raise ValueError("sources web réservées à une réponse ok ou retiree de décision mixte ou web")
        if len(sources_web) > NOMBRE_MAX_SOURCES_WEB or any(not 1 <= s.ordre <= ORDRE_MAX for s in sources_web):
            raise ValueError("sources web en trop ou ordre invalide")
        if any(not (s.titre and s.domaine and s.url.lower().startswith(("http://", "https://"))) for s in sources_web):
            raise ValueError("source web invalide")
    ordres = [s.ordre for s in sources] + [s.ordre for s in sources_web]
    if len(set(ordres)) != len(ordres):
        raise ValueError("ordre dupliqué")
    ecrit = await repository.finaliser_message_assistant(
        connexion, message_id, proprietaire_id, statut, contenu, decision, issue, web_non_consulte, motif_retrait,
        sujet_sensible,
    )
    if ecrit and sources:
        if await repository.inserer_sources(connexion, message_id, proprietaire_id, sources) != len(sources):
            raise ValueError("sources non écrites")  # inatteignable : le message vient d'être finalisé `ok`
    if ecrit and sources_web:
        if await repository.inserer_sources_web(connexion, message_id, proprietaire_id, sources_web) != len(sources_web):
            raise ValueError("sources web non écrites")  # inatteignable : le message vient d'être finalisé `ok`
    if ecrit and statut != "erreur":
        # Réponse régénérée (story 3.12) : la MÊME transaction masque l'ancienne réponse (jamais supprimée, ses Sources
        # restent en base). Un message `erreur` ne masque rien : l'ancienne réponse reste visible. Sans objet pour une
        # réponse ordinaire (aucune ligne masquée).
        try:
            masques = await repository.masquer_reponses_remplacees(connexion, message_id, proprietaire_id)
        except psycopg.errors.IntegrityError:
            raise MasquageRefuse("masquage refusé") from None  # la transaction de l'appelant est annulée
        if masques:
            # Story 4.4 : un message `ok` couvert par le résumé qui vient d'être masqué invalide le résumé, dans CETTE transaction.
            await invalider_si_absorbe(connexion, masques[0]["session_id"], proprietaire_id, [m["id"] for m in masques])
    return ecrit


async def statut_message(connexion: AsyncConnection, proprietaire_id: uuid.UUID, message_id: uuid.UUID) -> str | None:
    """Statut du message assistant du propriétaire, `None` s'il n'existe plus (distingue Session supprimée de
    message déjà reclassé quand `finaliser_message` renvoie faux)."""
    return await repository.statut_message_assistant(connexion, message_id, proprietaire_id)


async def reclasser_generations_orphelines(pool, delai_secondes: float) -> int:
    """Passe en `erreur` (story 3.13 ; `interrompue` avant elle) les messages assistant `en_generation` créés il y a plus de
    `delai_secondes` (arrêt brutal du serveur, coupure avant la première itération). Maintenance globale, sans propriétaire ;
    le texte déjà produit n'est pas conservé ; aucun masquage (un message `erreur` ne remplace rien). Renvoie le nombre de
    messages reclassés."""
    async with pool.connection() as connexion:
        async with connexion.transaction():
            reclasses, _ = await repository.reclasser_generations_orphelines(connexion, delai_secondes)
            return reclasses


def _triplet_page(ligne: dict) -> tuple | None:
    """(document_id, page, passage cité si Source `visuel`) d'une ligne `sources_citees` ; `None` sans Document, sans page
    numérique ou pour une Source web."""
    page = numero_de_page(ligne["page_ou_section"])
    if ligne["type"] == "web" or ligne["document_id"] is None or page is None:
        return None
    return (ligne["document_id"], page, ligne["passage_id"] if ligne["type"] == "visuel" else None)


def _page_seule(page_ou_section: str | None) -> str | None:
    page = numero_de_page(page_ou_section)
    return f"p. {page}" if page is not None else None


async def _construire_sources(connexion: AsyncConnection, lignes: list[dict]) -> dict[uuid.UUID, list[SourceCitee]]:
    """`SourceCitee` de chaque ligne `sources_citees`, groupées par message, dans l'ordre reçu (déjà trié par `ordre`).

    L'Extrait est lu dans `passages` par `documents.service` à partir de l'intervalle stocké ; passage introuvable
    (supprimé, réindexé, Document non actif) : la Source reste `disponible`, sans `extrait`, avec le nom du Document et
    la page figés. Story 3.14 : une Source de cours ou de vision est `document_supprime` quand son `document_id` est NULL
    (citations purgées par la suppression du Document) ou quand son Document n'est plus `actif` (suppression en cours, ou
    Source écrite pendant la suppression) : sans extrait, sans description, sans image, jamais de texte lu. Un passage
    disparu alors que le Document existe reste `disponible` (réindexation). `titre` = nom du Document figé."""
    non_actifs = await documents_service.documents_non_actifs(
        connexion, [ligne["document_id"] for ligne in lignes if ligne["type"] != "web" and ligne["document_id"] is not None]
    )
    supprimees = {
        i
        for i, ligne in enumerate(lignes)
        if ligne["type"] != "web" and (ligne["document_id"] is None or ligne["document_id"] in non_actifs)
    }
    lignes_lues = [ligne for i, ligne in enumerate(lignes) if i not in supprimees]
    demandes = []
    positions = []
    for i, ligne in enumerate(lignes):
        if i in supprimees:
            continue
        if ligne["type"] != "web" and ligne["passage_id"] is not None and ligne["extrait_debut"] is not None:
            demandes.append(
                documents_service.DemandeExtrait(ligne["passage_id"], ligne["extrait_debut"], ligne["extrait_fin"])
            )
            positions.append(i)
    lus = dict(zip(positions, await documents_service.lire_extraits(connexion, demandes), strict=True))
    # Rendu de page et description (story 3.10) : UNE requête groupée pour toutes les Sources, jamais le Storage.
    pages = await documents_service.lire_pages_citees(
        connexion,
        [c for c in (_triplet_page(ligne) for ligne in lignes_lues) if c is not None],
    )
    par_message: dict[uuid.UUID, list[SourceCitee]] = {}
    for i, ligne in enumerate(lignes):
        lu = lus.get(i)
        supprimee = i in supprimees
        triplet = None if supprimee else _triplet_page(ligne)
        info = pages.get(triplet) if triplet is not None else None
        par_message.setdefault(ligne["message_id"], []).append(
            SourceCitee(
                id=ligne["id"],
                ordre=ligne["ordre"],
                type=ligne["type"],
                titre=(ligne["nom_document"] if ligne["type"] != "web" else ligne["titre"]) or "",
                # Source « document supprimé » : seulement la page, jamais le libellé de section (stocké inchangé en base).
                page_ou_section=_page_seule(ligne["page_ou_section"]) if supprimee else ligne["page_ou_section"],
                extrait=lu.texte if lu else None,
                # Source web : l'extrait est celui figé à l'écriture ; `partiel` vient de la colonne `extrait_web_partiel`
                # (extrait coupé par le serveur), jamais du texte de l'extrait.
                partiel=(lu.partiel if lu else False) or bool(ligne["extrait_web_partiel"]),
                matiere=lu.matiere if lu else None,
                etat="document_supprime" if supprimee else "disponible",
                image_disponible=info.image_disponible if info else False,
                description_page=info.description if info else None,
                url=ligne["url"],
                domaine=ligne["domaine"],
                extrait_web=ligne["extrait_web"],
            )
        )
    return par_message


async def purger_citations_document(document_id: uuid.UUID, transaction: AsyncConnection) -> int:
    """Story 3.14 : citations d'un Document supprimé (transaction 2 de la suppression, story 2.8).

    `transaction` est l'unité de travail de l'APPELANT (`documents.service`) : aucune transaction n'est ouverte ici, une
    erreur remonte et annule toute la suppression. Les Sources du Document deviennent « document supprimé » dès la
    validation de cette transaction (`passage_id` et `document_id` NULL), nom et page figés conservés. Idempotente."""
    return await repository.purger_citations_document(transaction, document_id)


def image_introuvable() -> ErreurApplicative:
    return documents_service.image_introuvable()


async def lire_image_de_source(
    pool, stockage, proprietaire_id: uuid.UUID, session_id: str, source_id: str
) -> bytes:
    """Image WebP de la page citée par une Source (story 3.10) ; `404 IMAGE_INTROUVABLE` pour toute situation non
    servable, sans en révéler la cause. Une connexion COURTE vérifie la Source (une requête filtrée par propriétaire) puis
    est rendue au pool AVANT la lecture du Storage. La page vient de la ligne `sources_citees`."""
    try:
        session = uuid.UUID(session_id)
        source = uuid.UUID(source_id)
    except ValueError:
        raise image_introuvable() from None
    async with pool.connection() as connexion:
        async with connexion.transaction():
            ligne = await repository.source_pour_image(connexion, session, source, proprietaire_id)
    page = numero_de_page(ligne["page_ou_section"]) if ligne else None
    if ligne is None or page is None or ligne["nb_pages"] is None or page > ligne["nb_pages"]:
        raise image_introuvable()  # page au-delà du nombre de pages du Document : jamais d'objet cherché
    return await documents_service.lire_image_page(stockage, ligne["document_id"], page)


async def sources_du_message(
    connexion: AsyncConnection, proprietaire_id: uuid.UUID, session_id: uuid.UUID, message_id: uuid.UUID
) -> list[SourceCitee]:
    """Sources citées d'UNE réponse `ok` de la Session de l'appelant, par `ordre` (liste vide sinon). Même
    construction que `GET …/messages` : le schéma `SourceCitee` est unique."""
    lignes = await repository.lister_sources(connexion, session_id, proprietaire_id, message_id)
    return (await _construire_sources(connexion, lignes)).get(message_id, [])


_CHAMPS_MESSAGE = ("id", "role", "contenu", "statut", "cree_le", "decision", "issue", "web_non_consulte", "evaluation", "masquee", "remplace_message_id", "motif_retrait", "sujet_sensible")


def _cle_message(ligne: dict) -> tuple[datetime.datetime, int, uuid.UUID]:
    """Clé d'ordre d'un message : `(cree_le, rang, id)`, rang 0 pour une question et 1 pour une réponse."""
    return ligne["cree_le"], 0 if ligne["role"] == "utilisateur" else 1, ligne["id"]


def encoder_curseur_messages(session_id: uuid.UUID, cle: tuple[datetime.datetime, int, uuid.UUID]) -> str:
    """Curseur opaque de la page antérieure : clé du plus ancien message de la page, liée à la Session (base64 URL)."""
    brut = json.dumps([str(session_id), cle[0].isoformat(), cle[1], str(cle[2])], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(brut).decode().rstrip("=")


def decoder_curseur_messages(curseur: str, session_id: uuid.UUID) -> tuple[datetime.datetime, int, uuid.UUID]:
    """Inverse de `encoder_curseur_messages` ; toute valeur invalide, ou produite pour une autre Session, donne
    `422 REQUETE_INVALIDE` (détail jamais renvoyé)."""
    try:
        if len(curseur) > 300 or not curseur.isascii():
            raise ValueError
        brut = base64.urlsafe_b64decode(curseur + "=" * (-len(curseur) % 4))
        session, date, rang, identifiant = json.loads(brut)
        if not isinstance(date, str) or not isinstance(session, str) or type(rang) is not int or rang not in (0, 1):
            raise ValueError
        instant = datetime.datetime.fromisoformat(date)
        if instant.tzinfo is None or uuid.UUID(session) != session_id:
            raise ValueError
        return instant, rang, uuid.UUID(identifiant)
    except (ValueError, TypeError, binascii.Error, AttributeError):
        raise ErreurApplicative("REQUETE_INVALIDE", "Requête invalide.", 422) from None


async def _assembler_messages(
    connexion: AsyncConnection, proprietaire_id: uuid.UUID, session_id: uuid.UUID, lignes: list[dict]
) -> list[dict]:
    """Messages de réponse à partir des lignes lues : texte et décision d'une Réponse `retiree` retirés, Sources des
    seules réponses `ok` DE CES LIGNES (même construction pour toute lecture : le schéma `SourceCitee` est unique)."""
    messages = [{cle: ligne[cle] for cle in _CHAMPS_MESSAGE} for ligne in lignes]
    ok = {m["id"] for m in messages if m["statut"] == "ok"}
    lignes_sources = [l for l in await repository.lister_sources(connexion, session_id, proprietaire_id) if l["message_id"] in ok]
    sources = await _construire_sources(connexion, lignes_sources)
    for message in messages:
        if message["statut"] == "retiree":
            message["contenu"] = ""  # le texte d'une Réponse retirée ne quitte jamais le serveur
            message["decision"] = message["issue"] = None  # ni sa décision ni son issue
            message["web_non_consulte"] = False
            message["sujet_sensible"] = False  # pas de Réponse à qualifier (la requête le garantit déjà)
        # Sources : seulement les réponses `ok` (la requête les filtre) ; liste vide pour tout autre message.
        message["sources"] = sources.get(message["id"], []) if message["statut"] == "ok" else []
    return messages


async def lister_messages(
    connexion: AsyncConnection,
    proprietaire_id: uuid.UUID,
    session_id: uuid.UUID,
    delai_reclassement: float | None = None,
) -> list[dict]:
    """Conversation COMPLÈTE de la Session de l'appelant (sans pagination ; la route utilise `page_messages`). Story 3.13 :
    avec `delai_reclassement`, les réponses `en_generation` de plus de ce délai sont d'abord reclassées `erreur`."""
    if delai_reclassement is not None:
        await reclasser_generations_expirees(connexion, proprietaire_id, session_id, delai_reclassement)
    lignes = await repository.lister_messages(connexion, session_id, proprietaire_id)
    if lignes is None:
        raise session_introuvable()
    return await _assembler_messages(connexion, proprietaire_id, session_id, lignes)


async def page_messages(
    connexion: AsyncConnection,
    proprietaire_id: uuid.UUID,
    session_id: uuid.UUID,
    limite: int,
    avant: str | None,
    delai_reclassement: float | None = None,
) -> dict:
    """Page de la conversation (story 4.2) : `{items, next_cursor}`. `items` = les `limite` derniers messages visibles
    (strictement avant `avant` s'il est donné), chronologiques ; la page COMMENCE par une question (si le plus ancien
    message retenu est une Réponse, les messages qui le précèdent sont ajoutés jusqu'à la question, la page dépasse
    alors `limite`) ; `next_cursor` désigne les messages plus anciens, nul s'il n'y en a plus. Le curseur est validé
    avant toute écriture ; le reclassement des générations orphelines (3.13) est réutilisé tel quel."""
    borne = decoder_curseur_messages(avant, session_id) if avant else None
    if delai_reclassement is not None:
        await reclasser_generations_expirees(connexion, proprietaire_id, session_id, delai_reclassement)
    lues = await repository.page_messages(connexion, session_id, proprietaire_id, limite + 1, borne)
    if lues is None:
        raise session_introuvable()
    page, reste = lues[:limite], lues[limite:]  # du plus récent au plus ancien ; `reste` : au plus un message plus ancien
    etendue = False
    while page and page[-1]["role"] != "utilisateur":
        if not reste:
            reste = await repository.page_messages(connexion, session_id, proprietaire_id, 1, _cle_message(page[-1])) or []
            if not reste:
                break  # Réponse sans question visible (défensif) : la page commence par elle
        page.append(reste.pop(0))
        etendue = True
    if page and not reste and etendue:
        reste = await repository.page_messages(connexion, session_id, proprietaire_id, 1, _cle_message(page[-1])) or []
    page.reverse()
    suivant = encoder_curseur_messages(session_id, _cle_message(page[0])) if page and reste else None
    return {"items": await _assembler_messages(connexion, proprietaire_id, session_id, page), "next_cursor": suivant}


# --------------------------------------------------------------------------- résumé glissant (stories 4.3 et 4.4)


@dataclass(frozen=True)
class ParametresResume:
    """Réglages du résumé (configuration : `RESUME_SEUIL`, `RESUME_FENETRE`, `RESUME_TAILLE_MAX`, `RESUME_MESSAGES_PAR_APPEL`,
    `RESUME_MESSAGE_TRONQUE`). `delai` : délai du petit modèle par appel (15 s, un nouvel essai dans l'adaptateur) ; plafond
    global de l'appel = 2 x `delai` + `marge`. `sel` : sel de pseudonymisation de l'identifiant de Session dans les journaux."""

    seuil: int = 10
    fenetre: int = 6
    taille_max: int = 1500
    messages_par_appel: int = 30
    message_tronque: int = 1200
    delai: float = 15.0
    marge: float = 4.0
    sel: str = "sel-local-non-production"

    @classmethod
    def depuis(cls, reglages) -> "ParametresResume":
        return cls(
            seuil=reglages.resume_seuil,
            fenetre=reglages.resume_fenetre,
            taille_max=reglages.resume_taille_max,
            messages_par_appel=reglages.resume_messages_par_appel,
            message_tronque=reglages.resume_message_tronque,
            delai=reglages.llm_delai_petit_secondes,
            marge=reglages.reecriture_marge_secondes,
            sel=reglages.sel_ip,
        )


def valider_resume(texte: str, taille_max: int) -> str:
    """Résumé conforme : non vide (après retrait des blancs de bord), au plus `taille_max` caractères, sans caractère nul.
    Sinon `SortieNonConforme` (le nouvel essai de l'adaptateur s'applique) : un résumé trop long n'est JAMAIS tronqué de force."""
    propre = texte.strip()
    if not propre or len(propre) > taille_max or "\x00" in propre:
        raise SortieNonConforme("Résumé vide, trop long ou invalide")
    return propre


def _pseudonyme(session_id: uuid.UUID, sel: str) -> str:
    """Identifiant de Session pseudonymisé des journaux du résumé (aucun texte, aucun identifiant en clair)."""
    return hashlib.sha256(f"{sel}:{session_id}".encode()).hexdigest()[:12]


def _texte_a_resumer(contenu: str, tronque: int) -> str:
    """Texte d'un message pour l'appel de résumé : marqueurs de citation `[n]` retirés, puis tronqué à `tronque` caractères."""
    return retirer_marqueurs(contenu).strip()[:tronque].rstrip()


def _type_d_echec(exc: BaseException) -> str:
    if isinstance(exc, TimeoutError):
        return "delai"
    if isinstance(exc, LLMQuotaEpuise):
        return "quota"
    if isinstance(exc, LLMRefusDefinitif):
        return "refus"
    if isinstance(exc, LLMIndisponible):
        return "indisponible"
    if isinstance(exc, SortieNonConforme):
        return "non_conforme"
    if isinstance(exc, psycopg.Error):
        return "base"
    return "interne"


_TACHES_RESUME: set[asyncio.Future] = set()
_RESUMES_EN_COURS: set[uuid.UUID] = set()  # Sessions dont un résumé est en production dans CE processus (évite un appel doublon)


async def planifier_resume(
    session_id: uuid.UUID,
    proprietaire_id: uuid.UUID,
    *,
    pool,
    llm: LLMClient | None,
    parametres: ParametresResume | None = None,
) -> "asyncio.Task | None":
    """Point d'entrée UNIQUE du résumé glissant (story 4.3), appelé par `chat.service` APRÈS l'émission de `fin` d'une Réponse
    `ok`, en tâche d'arrière-plan : il n'allonge jamais la Réponse. Évalue la Session (une lecture courte) ; si moins de
    `RESUME_SEUIL` messages `ok` ne sont pas encore résumés, aucun appel et aucune tâche (`None`) ; sinon lance (et renvoie) la
    tâche `produire_resume`. Rien n'est persisté : un résumé dû qui n'a pas pu être produit (échec, arrêt du serveur) est rattrapé
    à la Réponse `ok` suivante par ce même appel. Un résumé déjà en production pour cette Session dans ce processus n'est pas
    relancé. Aucune exception ne remonte (journal sans texte)."""
    parametres = parametres or ParametresResume()
    if llm is None or session_id in _RESUMES_EN_COURS:
        return None
    try:
        async with pool.connection() as connexion:
            async with connexion.transaction():
                etat = await repository.lire_pour_resume(connexion, session_id, proprietaire_id, parametres.fenetre, 0)
    except Exception as exc:  # CancelledError n'est pas interceptée
        journal.warning("resume_echec session=%s type=%s", _pseudonyme(session_id, parametres.sel), _type_d_echec(exc))
        return None
    if etat is None or etat["total"] < parametres.seuil or session_id in _RESUMES_EN_COURS:
        return None
    _RESUMES_EN_COURS.add(session_id)
    tache = asyncio.ensure_future(_produire_en_exclusivite(session_id, proprietaire_id, pool, llm, parametres))
    _TACHES_RESUME.add(tache)  # référence forte : la boucle ne garde que des références faibles
    tache.add_done_callback(_TACHES_RESUME.discard)
    return tache


async def _produire_en_exclusivite(session_id, proprietaire_id, pool, llm, parametres) -> bool:
    try:
        return await produire_resume(session_id, proprietaire_id, pool=pool, llm=llm, parametres=parametres)
    finally:
        _RESUMES_EN_COURS.discard(session_id)


async def produire_resume(
    session_id: uuid.UUID, proprietaire_id: uuid.UUID, *, pool, llm: LLMClient, parametres: ParametresResume
) -> bool:
    """Tâche de résumé (story 4.3). Vrai si un résumé a été écrit ; faux sinon (rien n'est écrit, aucune exception).

    1. UNE transaction de lecture : la Session du propriétaire (`resume`, borne, `version_resume` = `v`) et les messages
       concernés, au plus `RESUME_MESSAGES_PAR_APPEL`, les plus anciens non résumés d'abord, SANS les `RESUME_FENETRE` derniers ;
       la connexion est rendue AVANT l'appel du modèle.
    2. Appel du petit modèle (JSON strict `{"resume"}`, 15 s, un nouvel essai) : texte des messages tronqué à
       `RESUME_MESSAGE_TRONQUE` caractères, marqueurs `[n]` retirés ; ni Source, ni résultat web, ni nom de document. Échec
       (délai, quota, refus, sortie non conforme après le nouvel essai) : arrêt silencieux, journal `resume_echec` (identifiant
       pseudonymisé et type d'échec seulement).
    3. Écriture conditionnelle (`repository.ecrire_resume`) : une seule instruction `UPDATE … WHERE id AND proprietaire_id AND
       version_resume = :v`. Zéro ligne (Session supprimée, version changée par un autre résumé ou une invalidation, message
       absorbé retiré entre-temps) : arrêt sans erreur ni nouvel essai, journal `resume_ignore`."""
    pseudo = _pseudonyme(session_id, parametres.sel)
    try:
        async with pool.connection() as connexion:
            async with connexion.transaction():
                etat = await repository.lire_pour_resume(
                    connexion, session_id, proprietaire_id, parametres.fenetre, parametres.messages_par_appel
                )
        if etat is None or not etat["messages"] or etat["total"] < parametres.seuil:
            return False
        absorbes = etat["messages"]
        messages = [
            MessageContexte(role=m["role"], contenu=_texte_a_resumer(m["contenu"], parametres.message_tronque)) for m in absorbes
        ]
        utilisateur = resume_v1.message_utilisateur(
            blocs_de_resume(
                etat["resume"],
                messages,
                plafond_resume=parametres.taille_max,
                plafond_message=parametres.message_tronque,
            )
        )
        async with asyncio.timeout(2 * parametres.delai + parametres.marge):
            resume = await llm.resumer_session(
                resume_v1.systeme(parametres.taille_max),
                utilisateur,
                lambda texte: valider_resume(texte, parametres.taille_max),
            )
        async with pool.connection() as connexion:
            async with connexion.transaction():
                ecrit = await repository.ecrire_resume(
                    connexion,
                    session_id,
                    proprietaire_id,
                    resume,
                    absorbes[-1]["id"],
                    etat["version"],
                    [m["id"] for m in absorbes],
                )
    except Exception as exc:  # CancelledError n'est pas interceptée : jamais de texte dans le journal
        journal.warning("resume_echec session=%s type=%s", pseudo, _type_d_echec(exc))
        return False
    if not ecrit:
        journal.info("resume_ignore session=%s", pseudo)
    return ecrit
