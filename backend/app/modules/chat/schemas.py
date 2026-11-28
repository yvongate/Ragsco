"""Contrat des six événements SSE (AD-29) : modèles Pydantic et schéma JSON exporté.

Les charges utiles du flux de `POST /api/v1/sessions/{session_id}/messages` sont construites à partir de ces
modèles (pipeline) et le fichier `backend/contrats/evenements-sse.schema.json` en est dérivé (test de contrat
`tests/test_recherche_generation.py` : il compare le schéma généré au fichier versionné et échoue en cas de dérive ;
régénération explicite avec `REGENERER_CONTRATS=1`). Le frontend
(story 3.5) lit ce fichier pour valider ses types ; voir `backend/contrats/README.md`.

Aucun libellé d'interface n'est produit par le serveur : seulement des codes (AR-26).
"""

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.modules.sessions.schemas import SourceCitee  # définition UNIQUE (story 3.8), partagée avec GET …/messages

VERSION_CONTRAT = "1"


class _Evenement(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EtapeEvenement(_Evenement):
    """`etape` : progression de la recherche ; `nb_documents` (recherche : Documents interrogeables ; notation : Documents
    distincts des passages retenus), `nb_passages` (notation : passages retenus, 3.7) et `decision` (génération) sont
    facultatifs selon l'étape.

    Story 3.11 : `source` (facultatif) vaut `web` pour l'étape `recherche` qui signale la CONSULTATION WEB (décision `mixte` ou
    `web`, après la notation) ; absent, il s'agit de la recherche dans les cours. L'étape garde le nom `recherche` (AD-29 :
    aucune nouvelle étape) : un client qui ignore `source` affiche une recherche ordinaire, jamais une erreur.

    `reprise` (avec `decision`) : la Réponse affichée a été jugée non soutenue et va être régénérée une fois. Le client efface le
    texte et les Sources reçus ; les `jeton` suivants forment la nouvelle Réponse."""

    etape: Literal["analyse", "recherche", "notation", "generation", "verification", "reprise"]
    nb_documents: int | None = None
    nb_passages: int | None = None
    decision: Literal["cours", "mixte", "web"] | None = None
    source: Literal["web"] | None = None


class JetonEvenement(_Evenement):
    """`jeton` : un fragment du texte de la réponse."""

    texte: str


class SourcesEvenement(_Evenement):
    """`sources` : Sources citées de la réponse, SÉPARÉES : `cours` (types `cours` et `visuel`) puis `web` (type `web`, story
    3.11), émis AVANT `fin` quand au moins une Source est citée. Chaque `SourceCitee` est celle de
    `GET /sessions/{id}/messages`."""

    message_id: uuid.UUID
    cours: list[SourceCitee]
    web: list[SourceCitee]


class RetraitEvenement(_Evenement):
    """`retrait` : la réponse affichée est retirée (contrôle de sortie, epic 5)."""

    message_id: uuid.UUID
    motif: Literal["sources_insuffisantes", "verification_indisponible", "contenu_non_conforme", "reponse_trop_longue"]


class FinEvenement(_Evenement):
    """`fin` : dernier événement d'une réponse réussie. `decision` : `cours` (réponse sur les cours), `mixte` (cours et
    complément web, ou cours seuls si le web n'a pas pu être consulté) ou `web` (aucun cours ne suffit : `issue` = `ok`
    quand la réponse repose sur des résultats web, `AUCUNE_SOURCE_FIABLE` sans résultat ou si le web est indisponible,
    aucune génération, message vide). Complément hors des cours (story 9.2) : `web` avec `issue` `ok` est aussi une réponse
    sans aucune Source (ni événement `sources`), faite d'un complément seul. `web_non_consulte` (story 3.11) : vrai quand le complément web était nécessaire
    (`mixte` ou `web`) mais n'a pas pu être consulté (délai ou erreur du service de recherche). Le schéma accepte
    `decision` nul pour une réponse de conversation (story 9.1 : salutation, remerciement ou présentation, texte préécrit sans
    recherche ni Source ; `statut` `ok`, `issue` `ok`, `web_non_consulte` et `sujet_sensible` faux). Exception à l'absence de
    recherche : un message de conversation classé `hors_cadre` au niveau du refus passe d'abord par la contre-vérification par
    le cours."""

    message_id: uuid.UUID
    statut: Literal["ok", "retiree"]
    decision: Literal["cours", "mixte", "web"] | None
    issue: Literal["ok", "AUCUNE_SOURCE_FIABLE"]
    web_non_consulte: bool
    sujet_sensible: bool


class ErreurEvenement(_Evenement):
    """`erreur` : `panne` (question conservée, « Renvoyer ») ou `refus` (epic 5) ; `retry_after` en secondes."""

    type: Literal["refus", "panne"]
    code: Literal[
        "FOURNISSEUR_IA_INDISPONIBLE",
        "RECHERCHE_INDISPONIBLE",
        "SESSION_SUPPRIMEE",
        "SERVICE_INDISPONIBLE",
        "COMPTE_DESACTIVE",
        "CONNEXION_EXPIREE",  # story 3.13 : session d'authentification révoquée en cours de flux (AR-31), rien d'écrit
        "ERREUR_INTERNE",
        "REFUS_GARDE_FOU",
        "PII_CONFIRMATION_REQUISE",
        "RATE_LIMITED",
        "IA_CREDIT_EPUISE",  # 2026-11-27 : crédit du fournisseur d'IA épuisé (402 ou quota), panne durable, question conservée
    ]
    retry_after: int | None = None


EVENEMENTS: dict[str, type[BaseModel]] = {
    "etape": EtapeEvenement,
    "jeton": JetonEvenement,
    "sources": SourcesEvenement,
    "retrait": RetraitEvenement,
    "fin": FinEvenement,
    "erreur": ErreurEvenement,
}


def charge(modele: BaseModel, **options) -> dict:
    """Charge utile JSON d'un événement ; les champs facultatifs absents sont omis, sauf avec `exclude_none=False`."""
    options.setdefault("exclude_none", True)
    return modele.model_dump(mode="json", **options)


def construire_schema_evenements() -> dict:
    """Schéma JSON (brouillon 2020-12) des six événements : `evenements.<nom>` référence `$defs`."""
    definitions: dict[str, dict] = {}
    references: dict[str, dict] = {}
    for nom, modele in EVENEMENTS.items():
        schema = modele.model_json_schema(ref_template="#/$defs/{model}")
        for cle, valeur in schema.pop("$defs", {}).items():
            definitions[cle] = valeur
        definitions[modele.__name__] = schema
        references[nom] = {"$ref": f"#/$defs/{modele.__name__}"}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Événements SSE de Ragsco",
        "description": (
            "Charges utiles (champ `data:` JSON) des six événements du flux "
            "POST /api/v1/sessions/{session_id}/messages ; `evenements` associe le nom de l'événement (champ `event:`) "
            "à son schéma. Contrat AD-29, version " + VERSION_CONTRAT + "."
        ),
        "x-version-contrat": VERSION_CONTRAT,
        "evenements": references,
        "$defs": definitions,
    }
