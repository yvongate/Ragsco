"""Routeur du module `admin` : comptes Étudiants (stories 6.2 et 6.3), tableau de bord et statistiques (6.4 et 6.5), garde-fous (6.7), sous `/api/v1/admin/…`, réservé à l'Administrateur.

Aucune route d'ajout ni de modification d'adresse : seuls la lecture de la liste et le changement d'accès existent."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from psycopg import AsyncConnection

from app.core.deps import exiger_administrateur, exiger_administrateur_court, unite_de_travail
from app.modules.admin import service
from app.modules.admin.schemas import AccesEntree, CompteListe, CompteReponse, GardeFous, Statistiques, TableauDeBord

router = APIRouter(prefix="/admin", tags=["admin"])

REPONSES_COMMUNES = {
    401: {"description": "CONNEXION_EXPIREE : jeton absent ou invalide, session révoquée, profil absent"},
    403: {"description": "ACCES_REFUSE (non administrateur), EMAIL_ABSENT ou COMPTE_DESACTIVE"},
    503: {"description": "SERVICE_INDISPONIBLE (base de données) ou AUTH_INDISPONIBLE"},
}


@router.get(
    "/etudiants",
    response_model=CompteListe,
    responses={**REPONSES_COMMUNES, 422: {"description": "REQUETE_INVALIDE : `q`, `tri`, `sens`, `limite` ou `curseur` invalide"}},
)
async def lister_etudiants(
    q: Annotated[str | None, Query(max_length=400, description="Recherche sur l'e-mail et le nom (100 caractères au plus)")] = None,
    tri: Annotated[
        Literal["adresse", "derniere_connexion"] | None, Query(description="Clé de tri (défaut : derniere_connexion)")
    ] = None,
    sens: Annotated[
        Literal["asc", "desc"] | None, Query(description="Sens du tri (défaut : desc pour derniere_connexion, asc sinon)")
    ] = None,
    limite: Annotated[int, Query(ge=1, le=service.TAILLE_PAGE_MAX, description="Taille de page")] = service.TAILLE_PAGE_DEFAUT,
    curseur: Annotated[str | None, Query(max_length=service.LONGUEUR_MAX_CURSEUR, description="Curseur opaque")] = None,
    _: dict = Depends(exiger_administrateur),
    connexion: AsyncConnection = Depends(unite_de_travail, scope="function"),
):
    """Liste paginée par curseur des comptes (statut, dernière connexion, nombre de questions) ; aucun contenu de Session."""
    return await service.lister_etudiants(connexion, tri=tri, sens=sens, q=q, limite=limite, curseur=curseur)


@router.put(
    "/etudiants/{id}/acces",
    response_model=CompteReponse,
    responses={
        **REPONSES_COMMUNES,
        404: {"description": "COMPTE_INTROUVABLE : identifiant inconnu ou mal formé"},
        409: {"description": "ADMIN_NON_DESACTIVABLE : le compte de l'Administrateur ne peut pas être désactivé"},
        422: {"description": "REQUETE_INVALIDE : `actif` absent ou non booléen, champ supplémentaire"},
    },
)
async def changer_acces(
    id: str,
    corps: AccesEntree,
    request: Request,
    _: dict = Depends(exiger_administrateur_court),
):
    """Active (`actif: true`) ou désactive (`actif: false`) un compte ; idempotent ; effet à la requête suivante du compte."""
    return await service.changer_acces(request.app.state.pool, request.app.state.auth_admin, id, corps.actif)


# `int` + contrôle explicite (un `Literal[7, 30]` refuserait « 30 » reçu en texte de requête) ; l'énumération reste publiée.
PERIODE = Query(description="Période en jours UTC, aujourd'hui compris : 7 ou 30 (défaut 30)", json_schema_extra={"enum": [7, 30]})


@router.get(
    "/tableau-de-bord",
    response_model=TableauDeBord,
    responses={**REPONSES_COMMUNES, 422: {"description": "REQUETE_INVALIDE : `periode` différente de 7 et 30"}},
)
async def tableau_de_bord(
    request: Request,
    periode: Annotated[int, PERIODE] = 30,
    _: dict = Depends(exiger_administrateur_court),
):
    """Chiffres exacts des Documents, des Étudiants, des Sessions et des questions, série par jour et activité récente des Documents.
    Lecture seule ; aucun contenu de Session ; 503 entier si une lecture échoue au-delà de 5 s."""
    return await service.tableau_de_bord(request.app.state.pool, service.valider_periode(periode))


@router.get(
    "/statistiques",
    response_model=Statistiques,
    responses={**REPONSES_COMMUNES, 422: {"description": "REQUETE_INVALIDE : `periode` différente de 7 et 30"}},
)
async def statistiques(
    request: Request,
    periode: Annotated[int, PERIODE] = 30,
    _: dict = Depends(exiger_administrateur_court),
):
    """Matières les plus interrogées, Documents les plus cités, évolution des questions et des erreurs de l'assistant.
    Compteurs seulement : aucun texte de question, aucun identifiant d'Étudiant, de Session ou de message."""
    return await service.statistiques(
        request.app.state.pool, service.valider_periode(periode), request.app.state.settings.statistiques_min_jours
    )


@router.get(
    "/garde-fous",
    response_model=GardeFous,
    responses={**REPONSES_COMMUNES, 422: {"description": "REQUETE_INVALIDE : `periode` différente de 7 et 30"}},
)
async def garde_fous(
    request: Request,
    periode: Annotated[int, PERIODE] = 30,
    _: dict = Depends(exiger_administrateur_court),
):
    """Déclenchements agrégés des garde-fous (demandes refusées, tentatives d'injection, Réponses retirées, dépassements de la limite
    par minute) et hausse inhabituelle. Comptes seulement : aucun texte de question, aucune adresse, aucun identifiant."""
    return await service.garde_fous(
        request.app.state.pool,
        service.valider_periode(periode),
        request.app.state.settings.statistiques_min_jours,
        request.app.state.garde_fous,
    )
