import datetime
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SessionReponse(BaseModel):
    id: uuid.UUID
    titre: str | None
    cree_le: datetime.datetime


class SessionResume(BaseModel):
    """Ligne de la liste de la barre latérale ; `titre` est une DONNÉE (échappée à l'affichage), nul par défense."""

    id: uuid.UUID
    titre: str | None
    cree_le: datetime.datetime
    maj_le: datetime.datetime


class RenommageEntree(BaseModel):
    """Corps de `PATCH /sessions/{id}` : le titre est le seul champ ; la normalisation et les bornes (1 à 80 caractères) sont
    validées par `sessions.service` (`details.champ = "titre"`)."""

    model_config = ConfigDict(extra="forbid")

    titre: str = Field(max_length=500)  # borne généreuse avant normalisation (la limite utile est de 80 caractères)


class SessionsReponse(BaseModel):
    items: list[SessionResume]
    next_cursor: str | None


class QuestionEntree(BaseModel):
    """Corps de `POST /sessions/{id}/messages`. La longueur est validée par `sessions.service`
    (`QUESTION_TROP_LONGUE` est un code distinct de `REQUETE_INVALIDE`)."""

    model_config = ConfigDict(extra="forbid")

    client_message_id: uuid.UUID
    contenu: str
    # Story 5.4 : l'Étudiant a vu l'avertissement `PII_CONFIRMATION_REQUISE` et envoie quand même la MÊME question. Faux par
    # défaut ; sans effet sur un texte sans donnée personnelle ; vaut avertissement, jamais consentement : jamais conservé.
    pii_confirmee: bool = False


class SourceCitee(BaseModel):
    """Source citée par une réponse (AD-30) : UNE définition, utilisée par l'événement SSE `sources` (via
    `chat.schemas`) et par `GET /sessions/{id}/messages` ; le type TypeScript est généré depuis l'OpenAPI.

    `titre` est le nom du Document figé à l'écriture, `matiere` est lu à l'affichage, `extrait` est lu dans le passage
    par `documents.service` à partir de l'intervalle stocké (400 caractères au plus ; absent si le passage est
    introuvable). Toute valeur textuelle est une DONNÉE (échappée côté client). `description_page` (story 3.10) est la description
    générée de la page citée (passage `visuel` hors quarantaine de la tentative courante, 400 caractères au plus) ;
    `image_disponible` ne lit jamais le Storage.

    Source web (story 3.11, `type = 'web'`) : `titre`, `url` (absolue `http(s)`), `domaine` et `extrait_web` (400 caractères
    au plus) sont les valeurs du service de recherche, FIGÉES à l'écriture, jamais relues depuis le web ni issues du texte du
    modèle ; `extrait` (nul), `image_disponible` (faux), `description_page` (nul), `matiere` (nul) et `page_ou_section` (nul)
    ne s'appliquent pas ; `partiel` est vrai quand `extrait_web` a été coupé par le serveur (colonne `extrait_web_partiel`). Pour une Source de
    cours ou de vision, `url`, `domaine` et `extrait_web` sont nuls."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    ordre: int
    type: Literal["cours", "web", "visuel"]
    titre: str
    page_ou_section: str | None = None
    extrait: str | None = Field(default=None, max_length=400)
    partiel: bool = False
    matiere: str | None = None
    etat: Literal["disponible", "document_supprime"] = "disponible"
    image_disponible: bool = False
    description_page: str | None = Field(default=None, max_length=400)
    url: str | None = None
    domaine: str | None = None
    extrait_web: str | None = Field(default=None, max_length=400)


class MessageReponse(BaseModel):
    id: uuid.UUID
    role: Literal["utilisateur", "assistant"]
    contenu: str
    statut: Literal["ok", "retiree", "interrompue", "erreur"]
    cree_le: datetime.datetime
    # Story 3.7 : décision et issue d'une réponse finalisée ; nulles pour une question, une réponse interrompue ou en
    # erreur et pour les messages antérieurs à la migration 0012. Le frontend lit `issue` pour l'aveu fixe.
    decision: Literal["cours", "mixte", "web"] | None = None
    issue: Literal["ok", "AUCUNE_SOURCE_FIABLE"] | None = None
    # Story 3.11 : vrai quand le complément web était nécessaire (`mixte` ou `web`) mais n'a pas pu être consulté ; faux pour
    # toute autre réponse, pour une question et pour les messages antérieurs à la migration 0014.
    web_non_consulte: bool = False
    # Story 5.6 : motif du retrait d'une réponse `retiree` (code, jamais un texte d'interface) ; nul pour tout autre message.
    motif_retrait: (
        Literal["sources_insuffisantes", "verification_indisponible", "contenu_non_conforme", "reponse_trop_longue"] | None
    ) = None
    # Story 5.5 : drapeau de sujet sensible (médical, juridique, financier) d'une réponse `ok` ; la note fixe est lue dans
    # `lib/messages/` par le frontend. Faux pour une question, pour tout autre statut et pour les messages antérieurs à la migration 0023.
    sujet_sensible: bool = False
    # Story 3.12 : évaluation de l'Étudiant sur une réponse (`positive`, `negative`, nulle sinon et pour une question) ;
    # `masquee` est toujours faux ici (une réponse remplacée par une régénération n'est jamais renvoyée) ;
    # `remplace_message_id` identifie, pour une réponse régénérée, la réponse qu'elle a remplacée (nul sinon, y compris
    # quand la réponse remplacée a été supprimée).
    evaluation: Literal["positive", "negative"] | None = None
    masquee: bool = False
    remplace_message_id: uuid.UUID | None = None
    # Story 3.8 : Sources citées d'une réponse `ok`, triées par `ordre` ; liste vide pour tout autre message (question,
    # réponse sans citation, `retiree` : conservées en base mais masquées, `interrompue`, `erreur`).
    sources: list[SourceCitee] = Field(default_factory=list)


class MessagesReponse(BaseModel):
    """Page de la conversation (story 4.2) : `items` chronologiques ; `next_cursor` (opaque) désigne la page des messages
    plus anciens, nul s'il n'y en a plus."""

    items: list[MessageReponse]
    next_cursor: str | None = None


class EvaluationEntree(BaseModel):
    """Corps de `PUT /sessions/{id}/messages/{message_id}/evaluation` : `evaluation` est OBLIGATOIRE (`null` retire
    l'évaluation) ; toute autre valeur, tout champ en trop ou l'absence du champ donne `422 REQUETE_INVALIDE`."""

    model_config = ConfigDict(extra="forbid")

    evaluation: Literal["positive", "negative"] | None


class EvaluationReponse(BaseModel):
    id: uuid.UUID
    evaluation: Literal["positive", "negative"] | None


class HistoriqueSupprimeReponse(BaseModel):
    """Réponse de `DELETE /me/sessions` (story 4.8) : nombre de Sessions supprimées (0 si l'historique était vide)."""

    supprimees: int
