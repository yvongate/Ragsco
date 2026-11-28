"""Port `PipelineReponse` : produit, sous forme d'événements SSE, la réponse à une question enregistrée.

Le pipeline ne lit ni n'écrit aucune table de Sessions : `chat.service` l'orchestre et passe par
`sessions.service` pour finaliser le message assistant. La story 3.2 fournit l'implémentation réelle ;
les tests injectent un faux (`tests/fakes/pipeline_reponse_faux.py`). Implémentation réelle : `chat.pipeline`.

Événements (noms fixes, AD-29) : `etape`, `jeton` (`{"texte": ...}`), `sources`, `retrait`, `fin`, `erreur`.
La classification et la réécriture sont faites par `classer` (story 5.1, UN appel du petit modèle pour toute question) avant
la création des messages ; la question autonome (seulement si la Session a un contexte) et le drapeau `sujet_sensible` sont
transmis par `DemandeReponse` ; `etape` `analyse` est toujours le premier événement du flux.
Un pipeline termine par `fin` (réponse complète) ou `erreur` ; sans l'un des deux, le message est `erreur`.
Événement interne `citations` (story 3.8), émis une fois avant `fin` quand une réponse a été générée : il porte (champ
`interne`) le texte à enregistrer, marqueurs invalides retirés, et les Sources citées ; `chat.service` ne l'émet pas
dans le flux, il l'écrit avec le texte et le statut puis émet `sources` (jamais avant l'écriture réussie).
"""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict

from app.ports.llm_client import Classification, Intention


class MessageContexte(BaseModel):
    """Un message `ok` du contexte : `role` (`utilisateur` ou `assistant`) et son texte tel qu'enregistré."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    role: Literal["utilisateur", "assistant"]
    contenu: str


class ContexteSession(BaseModel):
    """Contexte immuable d'une question (objet Pydantic gelé), construit UNE seule fois par `sessions.service`
    (`construire_contexte`) : les derniers messages `ok` de la Session, en ordre chronologique, sans passage ni
    contenu web, et le résumé de Session (`None` : jamais de résumé avant la story 4.4, le bloc de données
    correspondant est alors absent des prompts). Passé tel quel à la réécriture puis à la génération."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    messages: tuple[MessageContexte, ...] = ()
    resume: str | None = None


@dataclass(frozen=True)
class EvenementSSE:
    """Un événement du pipeline. `interne` (story 3.8) porte, pour un événement INTERNE (nom `citations`, jamais
    émis dans le flux), la production des Sources que `chat.service` écrit ; absent des événements SSE ordinaires."""

    nom: str
    donnees: dict
    interne: object | None = None


@dataclass(frozen=True)
class RepriseGeneration:
    """Portée en INTERNE par l'événement `etape` `reprise` (Réponse jugée non soutenue, régénérée une fois) : de quoi écrire
    et annoncer la Réponse `retiree` si le flux échoue ensuite (Stop, délai global, panne)."""

    decision: str | None = None
    web_non_consulte: bool = False


@dataclass(frozen=True)
class ModeComplement:
    """Portée en INTERNE par l'événement `etape` `generation` quand l'interrupteur du complément est allumé (story 9.2) :
    `admis` dit si un complément hors des cours est permis. `chat.service` en a besoin pour normaliser le marqueur du texte
    d'une réponse qui n'aboutit pas ; absente (interrupteur éteint), ce texte est écrit comme avant."""

    admis: bool


@dataclass(frozen=True)
class PanneDeReprise:
    """Portée en INTERNE par un `retrait` : la reprise n'a pas abouti à cause d'une panne (fournisseur, délai, incident), que
    `chat.service` compte comme les autres pannes."""


@dataclass(frozen=True)
class SourceProduite:
    """Une Source de cours citée, telle que produite par le pipeline (story 3.8) et écrite par `sessions.service`.
    `ordre` est le numéro `[n]` du prompt ; l'Extrait est un INTERVALLE dans le texte du passage, jamais le texte."""

    ordre: int
    type: Literal["cours", "visuel"]
    passage_id: uuid.UUID
    document_id: uuid.UUID
    nom_document: str
    page_ou_section: str
    extrait_debut: int
    extrait_fin: int
    # Story 6.1 : Matière du Document au moment de la citation (copiée, jamais relue) ; sert aux compteurs `question_matiere` et
    # `document_cite`. `None` : inconnue (compteur de Matière non écrit).
    matiere_id: uuid.UUID | None = None


@dataclass(frozen=True)
class SourceWebProduite:
    """Une Source web citée (story 3.11) : `ordre` est le numéro `[n]` du prompt, qui continue la numérotation des
    passages de cours. `titre`, `url`, `domaine` et `extrait_web` sont les valeurs du service de recherche, figées à
    l'écriture : jamais celles du texte du modèle. Ni passage ni Document."""

    ordre: int
    titre: str
    url: str
    domaine: str
    extrait_web: str
    extrait_web_partiel: bool = False  # l'extrait a été coupé par le serveur (valeur fiable, jamais déduite du texte)


@dataclass(frozen=True)
class ProductionSources:
    """Charge de l'événement interne `citations` : `texte` = texte de la réponse à enregistrer (marqueurs invalides
    retirés), `sources` = Sources de cours effectivement citées et `sources_web` = Sources web effectivement citées
    (story 3.11), triées par `ordre` (vides : aucune citation)."""

    texte: str
    sources: tuple[SourceProduite, ...] = ()
    sources_web: tuple[SourceWebProduite, ...] = ()


@dataclass(frozen=True)
class DemandeReponse:
    proprietaire_id: uuid.UUID
    session_id: uuid.UUID
    message_utilisateur_id: uuid.UUID
    message_assistant_id: uuid.UUID
    question: str
    contexte: ContexteSession = field(default_factory=ContexteSession)
    # Question autonome calculée AVANT la création des messages (stories 3.6 et 5.1) ; `None` : premier message de la Session
    # (la question d'origine sert de question de recherche, la valeur rendue par le modèle est ignorée).
    question_autonome: str | None = None
    # Drapeau de la classification (story 5.1) : repris dans `fin.sujet_sensible` ; sa persistance relève de la story 5.5.
    sujet_sensible: bool = False
    # Intention de la classification (story 9.1) : `question` tant que l'interrupteur de la conversation est éteint.
    intention: Intention = "question"
    # Indications de la classification (story 9.2) : fausses tant que l'interrupteur du complément est éteint.
    propre_a_la_classe: bool = False
    besoin_web: bool = False
    # Story 9.4 : énoncé en cours, entier, seulement sur la voie de l'exercice (le message lui-même pour l'intention
    # `exercice`) ; `None` tant que l'interrupteur de l'exercice est inactif.
    enonce: str | None = None
    # Story 9.6 : quiz en cours, entier, seulement pour l'intention `reponse_quiz` ; `None` tant que la voie du quiz est inactive.
    quiz: str | None = None


class PipelineReponse(Protocol):
    async def classer(self, question: str, contexte: ContexteSession, *, avec_couverture: bool = True) -> Classification:
        """Classification et question autonome (stories 3.6 et 5.1) par UN appel du petit modèle, appelée par `chat.service`
        pour TOUTE question AVANT toute écriture. `avec_couverture=False` (aucun refus ne sera appliqué) : pas de contre-vérification
        d'un `hors_cadre` par le cours. Lève `LLMIndisponible` ou `SortieNonConforme` (échec fermé : `503
        FOURNISSEUR_IA_INDISPONIBLE` avant le flux, rien d'écrit). Story 9.4 : un argument `enonce` (énoncé en cours) n'est passé que lorsqu'il existe ; story 9.6 : de même pour `quiz`
        (quiz en cours). La
        décision de refus et l'usage de `question_autonome`
        (ignorée sans contexte) sont dans `chat.service`."""
        ...

    def executer(self, demande: DemandeReponse) -> AsyncIterator[EvenementSSE]:
        """Générateur asynchrone d'événements ; peut lever une exception (message `erreur`)."""
        ...
