"""Erreurs au format uniforme {code, message, retry_after?, details?, request_id}.

Les textes affichés à l'utilisateur viennent du frontend, indexés par `code` ;
`message` reste une description technique courte.

`CODES_ERREUR` est la table de TOUS les codes du serveur (AD-29, story 8.2) : statut(s) HTTP, origine (route, événement SSE `erreur`,
`code_erreur` d'indexation) et comportement attendu du client. `docs/api/erreurs.md` en est généré (`python -m app.documentation_api
--ecrire`) ; `tests/test_documentation_api.py` échoue si un code levé par le code manque ici, si un code d'ici n'existe plus dans le
code, si la documentation diverge ou si un code n'a pas de texte dans `frontend/src/lib/messages/`.
"""

import logging
from dataclasses import dataclass

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg import OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.contexte import request_id_var

journal = logging.getLogger("app.erreurs")


@dataclass(frozen=True)
class CodeErreur:
    statuts: tuple[int, ...]  # statuts HTTP possibles (vide : jamais une réponse HTTP d'erreur)
    origine: str  # ORIGINE_*
    client: str  # comportement attendu du client


ORIGINE_ROUTE = "route"
ORIGINE_EVENEMENT = "événement erreur"
ORIGINE_ROUTE_ET_EVENEMENT = "route et événement erreur"
ORIGINE_INDEXATION = "champ code_erreur d'un Document"
ORIGINE_ROUTE_EVENEMENT_ET_INDEXATION = f"route, {ORIGINE_EVENEMENT} et {ORIGINE_INDEXATION}"
ORIGINE_ISSUE = "champ issue de l'événement fin"
ORIGINE_INTERFACE = "interface (jamais émis par le serveur)"

RENVOYER = "Afficher le texte, proposer « Renvoyer » (la question est conservée)"
REFORMULER = "Afficher le texte, laisser reformuler ou corriger la saisie"
CONNEXION = "Écran de connexion"
INFORMER = "Afficher le texte, sans action de reprise"
REPLI = "Texte de repli générique"
MOTIF = "Afficher le motif ; relance possible"

# Table AD-29 : chaque code que le serveur peut émettre (route, événement SSE `erreur`, `code_erreur` d'indexation) et chaque code propre au
# client qui a un texte dans `lib/messages/erreurs.ts`. Triée par code dans le document généré.
CODES_ERREUR: dict[str, CodeErreur] = {
    # Authentification, accès, compte
    "CONNEXION_EXPIREE": CodeErreur((401,), ORIGINE_ROUTE_ET_EVENEMENT, CONNEXION),
    "EMAIL_ABSENT": CodeErreur((403,), ORIGINE_ROUTE, "Afficher le texte (ajouter une adresse e-mail vérifiée chez GitHub), aucun accès"),
    "COMPTE_DESACTIVE": CodeErreur((403,), ORIGINE_ROUTE_ET_EVENEMENT, "Écran « Accès refusé » ; en cours de flux, rien n'est écrit"),
    "ACCES_REFUSE": CodeErreur((403,), ORIGINE_ROUTE, "Page d'accès refusé (rôle insuffisant)"),
    "AUTH_INDISPONIBLE": CodeErreur((503,), ORIGINE_ROUTE, "Réessayer après `Retry-After` ; à la suppression de compte, relancer termine l'étape"),
    "COMPTE_INTROUVABLE": CodeErreur((404,), ORIGINE_ROUTE, "Afficher le texte, recharger la liste des comptes"),
    "ADMIN_NON_DESACTIVABLE": CodeErreur((409,), ORIGINE_ROUTE, INFORMER),
    "ADMIN_NON_SUPPRIMABLE": CodeErreur((409,), ORIGINE_ROUTE, INFORMER),
    # Requêtes, limites, indisponibilités
    "REQUETE_INVALIDE": CodeErreur((400, 409, 422), ORIGINE_ROUTE, REFORMULER),
    "RATE_LIMITED": CodeErreur((429,), ORIGINE_ROUTE_ET_EVENEMENT, "Attendre `retry_after` (secondes) avant de renvoyer"),
    "SERVICE_INDISPONIBLE": CodeErreur((503,), ORIGINE_ROUTE_ET_EVENEMENT, RENVOYER),
    "ERREUR_INTERNE": CodeErreur((500,), ORIGINE_ROUTE_ET_EVENEMENT, RENVOYER),
    "NON_TROUVE": CodeErreur((404,), ORIGINE_ROUTE, REPLI),
    "METHODE_NON_AUTORISEE": CodeErreur((405,), ORIGINE_ROUTE, REPLI),
    "ERREUR_HTTP": CodeErreur((), ORIGINE_ROUTE, REPLI),  # autre statut HTTP levé par le cadre applicatif
    # Sessions, messages, réponses
    "SESSION_INTROUVABLE": CodeErreur((404,), ORIGINE_ROUTE, "Afficher le texte, revenir à l'Accueil"),
    "SESSION_SUPPRIMEE": CodeErreur((), ORIGINE_EVENEMENT, "Afficher le texte, revenir à l'Accueil ; rien n'est écrit"),
    "MESSAGE_INTROUVABLE": CodeErreur((404,), ORIGINE_ROUTE, INFORMER),
    "IMAGE_INTROUVABLE": CodeErreur((404,), ORIGINE_ROUTE, INFORMER),
    "REGENERATION_IMPOSSIBLE": CodeErreur((409,), ORIGINE_ROUTE, INFORMER),
    "QUESTION_TROP_LONGUE": CodeErreur((422,), ORIGINE_ROUTE, REFORMULER),
    "PII_CONFIRMATION_REQUISE": CodeErreur((422,), ORIGINE_ROUTE_ET_EVENEMENT, "Dialogue de confirmation, renvoyer avec `pii_confirmee` si l'Étudiant confirme"),
    "REFUS_GARDE_FOU": CodeErreur((422,), ORIGINE_ROUTE_ET_EVENEMENT, REFORMULER),
    "HORS_CADRE": CodeErreur((422,), ORIGINE_ROUTE, REFORMULER),  # question sans rapport avec les matières (2026-11-22)
    "FOURNISSEUR_IA_INDISPONIBLE": CodeErreur((503,), ORIGINE_ROUTE_ET_EVENEMENT, RENVOYER),
    # Crédit du fournisseur d'IA épuisé (tout 402, ou quota) : panne durable jusqu'à la recharge. Aussi `code_erreur` d'un Document
    # dont l'indexation a échoué pour la même raison (texte d'administration dans `lib/messages/documents.ts`).
    "IA_CREDIT_EPUISE": CodeErreur(
        (503,),
        ORIGINE_ROUTE_EVENEMENT_ET_INDEXATION,
        "Afficher le texte (indisponibilité durable), la question est conservée, sans « Renvoyer » ; Document : recharger le crédit "
        "puis relancer l'indexation",
    ),
    "RECHERCHE_INDISPONIBLE": CodeErreur((), ORIGINE_EVENEMENT, RENVOYER),
    "AUCUNE_SOURCE_FIABLE": CodeErreur((), ORIGINE_ISSUE, "Afficher l'aveu (aucune source fiable), proposer de reformuler"),
    # Documents et Matières (administration)
    "DOCUMENT_INTROUVABLE": CodeErreur((404,), ORIGINE_ROUTE, INFORMER),
    "DOCUMENT_EN_SUPPRESSION": CodeErreur((409,), ORIGINE_ROUTE, INFORMER),
    "DOUBLON": CodeErreur((409,), ORIGINE_ROUTE, "Afficher le texte, lien vers le Document existant (`details.document_id`)"),
    "FICHIER_REFUSE": CodeErreur((422,), ORIGINE_ROUTE, INFORMER),
    "FICHIER_TROP_VOLUMINEUX": CodeErreur((413,), ORIGINE_ROUTE, INFORMER),
    "FORMAT_NON_PRIS_EN_CHARGE": CodeErreur((415,), ORIGINE_ROUTE, INFORMER),
    "INDEXATION_NON_RELANCABLE": CodeErreur((409,), ORIGINE_ROUTE, INFORMER),
    "MATIERE_EXISTANTE": CodeErreur((409,), ORIGINE_ROUTE, INFORMER),
    "MATIERE_INTROUVABLE": CodeErreur((404,), ORIGINE_ROUTE, INFORMER),
    "PASSAGE_INTROUVABLE": CodeErreur((404,), ORIGINE_ROUTE, INFORMER),
    "PASSAGE_OBSOLETE": CodeErreur((409,), ORIGINE_ROUTE, "Afficher le texte, recharger les passages en quarantaine"),
    # Échecs d'indexation d'un Document (`code_erreur`)
    "AUCUN_TEXTE": CodeErreur((), ORIGINE_INDEXATION, MOTIF),
    "FICHIER_ILLISIBLE": CodeErreur((), ORIGINE_INDEXATION, MOTIF),
    "NOMBRE_PAGES_EXCEDE": CodeErreur((), ORIGINE_INDEXATION, MOTIF),
    "VISION_INDISPONIBLE": CodeErreur((), ORIGINE_INDEXATION, MOTIF),
    "INDEXATION_DELAI_DEPASSE": CodeErreur((), ORIGINE_INDEXATION, MOTIF),
    "STOCKAGE_INDISPONIBLE": CodeErreur((), ORIGINE_INDEXATION, MOTIF),
    # Codes locaux du client (texte dans `lib/messages/erreurs.ts`)
    "FLUX_INTERROMPU": CodeErreur((), ORIGINE_INTERFACE, "Réponse interrompue : texte conservé, « Renvoyer »"),
    "QUESTION_EN_COURS": CodeErreur((), ORIGINE_INTERFACE, INFORMER),
    "ENVOI_EN_COURS": CodeErreur((), ORIGINE_INTERFACE, INFORMER),
}

_CODES_HTTP = {
    404: ("NON_TROUVE", "Ressource introuvable."),
    405: ("METHODE_NON_AUTORISEE", "Méthode non autorisée."),
}


class ErreurApplicative(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        statut: int,
        retry_after: int | None = None,
        details: dict | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.message = message
        self.statut = statut
        self.retry_after = retry_after
        self.details = details


def compte_desactive() -> ErreurApplicative:
    return ErreurApplicative("COMPTE_DESACTIVE", "Compte désactivé.", 403)


def corps_erreur(
    code: str, message: str, retry_after: int | None = None, details: dict | None = None
) -> dict:
    corps: dict = {"code": code, "message": message}
    if retry_after is not None:
        corps["retry_after"] = retry_after
    if details is not None:  # champ complémentaire facultatif (ex. DOUBLON : document_id)
        corps["details"] = details
    corps["request_id"] = request_id_var.get()
    return corps


def reponse_erreur(
    statut: int,
    code: str,
    message: str,
    retry_after: int | None = None,
    details: dict | None = None,
) -> JSONResponse:
    en_tetes = {"Retry-After": str(retry_after)} if retry_after is not None else None
    return JSONResponse(
        corps_erreur(code, message, retry_after, details), statut, headers=en_tetes
    )


def installer_gestionnaires(app: FastAPI) -> None:
    @app.exception_handler(ErreurApplicative)
    async def _applicative(_: Request, exc: ErreurApplicative):
        return reponse_erreur(exc.statut, exc.code, exc.message, exc.retry_after, exc.details)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, __: RequestValidationError):
        # Le détail de Pydantic reproduit les valeurs reçues : on ne le renvoie pas.
        return reponse_erreur(422, "REQUETE_INVALIDE", "Requête invalide.")

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        code, message = _CODES_HTTP.get(exc.status_code, ("ERREUR_HTTP", "Erreur HTTP."))
        return reponse_erreur(exc.status_code, code, message)

    # Couvre aussi PoolTimeout (sous-classe d'OperationalError).
    @app.exception_handler(OperationalError)
    async def _base(_: Request, exc: OperationalError):
        journal.error("Base de données indisponible", exc_info=exc)
        return reponse_erreur(503, "SERVICE_INDISPONIBLE", "Service indisponible.", 5)
