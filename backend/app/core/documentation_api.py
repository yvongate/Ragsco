"""Documentation de l'API portée par le schéma OpenAPI (story 8.2) : résumé français de CHAQUE route, étiquette de la sonde de santé,
mention du rôle Administrateur dans la description des routes d'administration et corps d'erreur commun `ErreurReponse`.

Table unique (méthode, chemin avec le préfixe `/api/v1`) -> résumé. Une route absente de la table fait échouer
`tests/test_documentation_api.py` (le test énumère les routes du schéma) ; une entrée sans route aussi. Le schéma exporté est écrit dans
`docs/api/openapi.json` par `python -m app.exporter_openapi --ecrire`."""

import json

from fastapi import FastAPI
from pydantic import BaseModel, Field


class ErreurReponse(BaseModel):
    """Corps de TOUTE réponse d'erreur HTTP (AD-29) : `{code, message, retry_after?, details?}` plus `request_id`. Le texte affiché vient du
    frontend, indexé par `code` ; `message` est une description technique courte."""

    code: str = Field(description="Code stable (table `docs/api/erreurs.md`)")
    message: str = Field(description="Description technique courte, jamais affichée telle quelle")
    retry_after: int | None = Field(default=None, description="Secondes à attendre avant de réessayer (aussi en-tête `Retry-After`)")
    details: dict | None = Field(default=None, description="Complément facultatif (par exemple `document_id` d'un doublon)")
    request_id: str | None = Field(default=None, description="Identifiant de requête (aussi en-tête `X-Request-ID`)")


RESUMES: dict[tuple[str, str], str] = {
    ("GET", "/health"): "Sonde de santé du service",
    ("GET", "/api/v1/me"): "Lire mon profil",
    ("POST", "/api/v1/me"): "Créer ou retrouver mon profil à la connexion",
    ("PATCH", "/api/v1/me"): "Changer mon mode d'affichage",
    ("DELETE", "/api/v1/me"): "Supprimer mon compte et toutes mes données",
    ("POST", "/api/v1/me/information-vue"): "Noter que l'information de première connexion a été vue",
    ("DELETE", "/api/v1/me/sessions"): "Supprimer tout mon historique",
    ("GET", "/api/v1/admin/acces"): "Vérifier l'accès à l'espace d'administration",
    ("GET", "/api/v1/admin/etudiants"): "Lister les comptes Étudiants",
    ("PUT", "/api/v1/admin/etudiants/{id}/acces"): "Activer ou désactiver un compte Étudiant",
    ("GET", "/api/v1/admin/tableau-de-bord"): "Lire le tableau de bord",
    ("GET", "/api/v1/admin/statistiques"): "Lire les statistiques d'usage",
    ("GET", "/api/v1/admin/garde-fous"): "Lire les déclenchements des garde-fous",
    ("POST", "/api/v1/admin/documents"): "Importer un Document PDF",
    ("GET", "/api/v1/admin/documents"): "Lister les Documents",
    ("POST", "/api/v1/admin/documents/{document_id}/indexation"): "Relancer l'indexation d'un Document",
    ("GET", "/api/v1/admin/matieres"): "Lister les Matières",
    ("GET", "/api/v1/admin/documents/{document_id}"): "Lire le détail d'un Document",
    ("PATCH", "/api/v1/admin/documents/{document_id}"): "Modifier un Document",
    ("DELETE", "/api/v1/admin/documents/{document_id}"): "Supprimer un Document",
    ("PATCH", "/api/v1/admin/matieres/{matiere_id}"): "Renommer une Matière",
    ("GET", "/api/v1/admin/documents/{document_id}/passages-en-quarantaine"): "Lister les passages en quarantaine d'un Document",
    ("POST", "/api/v1/admin/documents/{document_id}/passages/{passage_id}/autoriser"): "Autoriser un passage en quarantaine",
    ("DELETE", "/api/v1/admin/documents/{document_id}/passages/{passage_id}"): "Retirer un passage en quarantaine",
    ("POST", "/api/v1/sessions"): "Créer une Session",
    ("GET", "/api/v1/sessions"): "Lister mes Sessions",
    ("PATCH", "/api/v1/sessions/{session_id}"): "Renommer une Session",
    ("DELETE", "/api/v1/sessions/{session_id}"): "Supprimer une Session",
    ("GET", "/api/v1/sessions/{session_id}/messages"): "Lire les messages d'une Session",
    ("POST", "/api/v1/sessions/{session_id}/messages"): "Envoyer une question (flux SSE de la Réponse)",
    ("PUT", "/api/v1/sessions/{session_id}/messages/{message_id}/evaluation"): "Évaluer une Réponse",
    ("POST", "/api/v1/sessions/{session_id}/messages/{message_id}/regenerate"): "Régénérer une Réponse (flux SSE)",
    ("GET", "/api/v1/sessions/{session_id}/sources/{source_id}/image"): "Lire l'image de la page d'une Source citée",
}

MENTION_ADMINISTRATEUR = "Réservé à l'Administrateur (rôle administrateur lu dans `profils` à chaque requête ; `403 ACCES_REFUSE` pour un Étudiant)."
ETIQUETTE_SANTE = "sante"


REF_ERREUR = {"$ref": "#/components/schemas/ErreurReponse"}
DESCRIPTION_422 = "REQUETE_INVALIDE : paramètre ou identifiant mal formé, corps invalide (aucune valeur reçue n'est renvoyée)"


def enrichir_schema(schema: dict) -> dict:
    """Chaque réponse d'erreur (statut >= 400) déclare le corps `ErreurReponse` ; le `422 Validation Error` automatique de FastAPI (qui ne
    correspond pas au corps réel : `REQUETE_INVALIDE`) est remplacé et ses schémas, devenus inutiles, retirés."""
    for chemin, operations in schema.get("paths", {}).items():
        for methode, operation in operations.items():
            resume = RESUMES.get((methode.upper(), chemin))
            if resume is not None:
                operation["summary"] = resume
            if not operation.get("tags"):
                operation["tags"] = [ETIQUETTE_SANTE]
            description = operation.get("description", "")
            if "/api/v1/admin/" in chemin and "administrateur" not in description.lower():
                operation["description"] = "\n\n".join(p for p in (description.rstrip(), MENTION_ADMINISTRATEUR) if p)
    composants = schema.setdefault("components", {}).setdefault("schemas", {})
    composants["ErreurReponse"] = ErreurReponse.model_json_schema(ref_template="#/components/schemas/{model}")
    for operations in schema.get("paths", {}).values():
        for operation in operations.values():
            for statut, reponse in operation.get("responses", {}).items():
                if not (statut.isdigit() and int(statut) >= 400):
                    continue
                if "HTTPValidationError" in json.dumps(reponse):
                    reponse.clear()
                    reponse["description"] = DESCRIPTION_422
                reponse.setdefault("content", {"application/json": {"schema": REF_ERREUR}})
    reste = json.dumps(schema["paths"])
    for nom in ("HTTPValidationError", "ValidationError"):
        if f"#/components/schemas/{nom}" not in reste:
            composants.pop(nom, None)
    return schema


def documenter_routes(app: FastAPI) -> None:
    """Branche l'enrichissement du schéma OpenAPI (résumés français, étiquette de la sonde, rôle Administrateur dans la description, corps
    d'erreur commun) : à appeler après `include_router`. Le schéma est complété APRÈS sa génération par FastAPI (les routes des routeurs
    inclus ne sont pas modifiables une fois montées) et mis en cache une seule fois. Les identifiants d'opération restent ceux de FastAPI
    (uniques, référencés par les types générés)."""
    schema_de_base = app.openapi

    def schema_documente() -> dict:
        if app.openapi_schema is None:
            enrichir_schema(schema_de_base())  # `schema_de_base` met le schéma en cache : il est complété une seule fois
        return app.openapi_schema

    app.openapi = schema_documente
