import logging
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response
from psycopg import AsyncConnection

from app.core.deps import exiger_administrateur, exiger_administrateur_court, unite_de_travail
from app.modules.documents import service, televersement
from app.modules.documents.archive import BornesArchive
from app.modules.documents.schemas import (
    DocumentDetail,
    DocumentListe,
    DocumentReponse,
    MatiereReponse,
    ModificationDocument,
    PassagesEnQuarantaine,
    RenommageMatiere,
)

journal = logging.getLogger("app.documents")

router = APIRouter(tags=["admin"])

# Corps `multipart/form-data` décrit à la main : le flux est lu par `televersement` (borné), pas par FastAPI.
CORPS_IMPORT = {
    "required": True,
    "content": {
        "multipart/form-data": {
            "schema": {
                "type": "object",
                "required": ["fichier", "nom", "matiere", "categorie"],
                "properties": {
                    "fichier": {"type": "string", "format": "binary", "description": "PDF, 25 Mo au plus"},
                    "nom": {"type": "string", "minLength": 1, "maxLength": 200},
                    "matiere": {"type": "string", "minLength": 1, "maxLength": 100},
                    "categorie": {
                        "type": "string",
                        "enum": ["cours", "td", "tp", "examen", "ancien_sujet", "support_complementaire"],
                    },
                    "description": {"type": "string", "maxLength": 500},
                },
            }
        }
    },
}

REPONSES_IMPORT = {
    401: {"description": "CONNEXION_EXPIREE : jeton absent ou invalide, session révoquée, profil absent"},
    403: {"description": "ACCES_REFUSE (non administrateur), EMAIL_ABSENT ou COMPTE_DESACTIVE"},
    409: {"description": "DOUBLON : même SHA-256 ; `details.document_id` désigne le Document existant"},
    413: {"description": "FICHIER_TROP_VOLUMINEUX : plus de 25 Mo"},
    415: {
        "description": "FORMAT_NON_PRIS_EN_CHARGE : signature différente de %PDF- (ou fichier vide) ; "
        "`details.format_detecte` vaut `docx` ou `pptx` pour un fichier Word ou PowerPoint valide"
    },
    422: {
        "description": "FICHIER_REFUSE (extension et signature incohérentes, ou archive hors bornes) "
        "ou REQUETE_INVALIDE (champs invalides)"
    },
    503: {
        "description": "SERVICE_INDISPONIBLE (Storage ou base de données) ou AUTH_INDISPONIBLE"
    },
}


@router.post(
    "/admin/documents",
    status_code=201,
    response_model=DocumentReponse,
    openapi_extra={"requestBody": CORPS_IMPORT},
    responses=REPONSES_IMPORT,
)
async def importer_document(
    request: Request,
    taches: BackgroundTasks,
    _: dict = Depends(exiger_administrateur_court),
):
    """Importe un PDF (`multipart/form-data`) : dépôt privé puis Document `en_attente`.

    La réponse `201` ne change pas : l'indexation démarre en arrière-plan une fois la réponse envoyée.
    """
    reglages = request.app.state.settings
    async with televersement.recevoir(request, reglages.taille_max_fichier_octets) as formulaire:
        document = await service.importer(
            request.app.state.pool,
            request.app.state.file_storage,
            formulaire.fichier,
            formulaire.champs,
            BornesArchive(
                reglages.archive_entrees_max,
                reglages.archive_ratio_max,
                reglages.archive_taille_decompressee_max_octets,
            ),
        )
    taches.add_task(_lancer_indexation, request.app.state.indexeur)
    return document


async def _lancer_indexation(indexeur) -> None:
    """Tâche de fond FastAPI : coroutine, pour s'exécuter dans la boucle d'événements (pas un fil)."""
    indexeur.declencher()


REPONSES_RELANCE = {
    401: {"description": "CONNEXION_EXPIREE : jeton absent ou invalide, session révoquée, profil absent"},
    403: {"description": "ACCES_REFUSE (non administrateur), EMAIL_ABSENT ou COMPTE_DESACTIVE"},
    404: {"description": "DOCUMENT_INTROUVABLE : Document inexistant ou non actif"},
    409: {
        "description": "INDEXATION_NON_RELANCABLE : le Document n'est ni en `echec` ni en `termine` "
        "(`en_attente`, `en_cours`), sans effet"
    },
    503: {"description": "SERVICE_INDISPONIBLE (base de données) ou AUTH_INDISPONIBLE"},
}


@router.post(
    "/admin/documents/{document_id}/indexation",
    status_code=202,
    response_model=DocumentReponse,
    responses=REPONSES_RELANCE,
)
async def relancer_indexation(
    document_id: uuid.UUID,
    request: Request,
    taches: BackgroundTasks,
    _: dict = Depends(exiger_administrateur),
):
    """Relance l'indexation d'un Document en `echec` ou `termine` (`en_attente`, code d'erreur effacé), puis la
    tâche reprend la file. Depuis `termine` (réindexation), les passages restent en base jusqu'au `termine` suivant."""
    document = await service.relancer_indexation(request.app.state.pool, document_id)
    taches.add_task(_lancer_indexation, request.app.state.indexeur)
    return document


REPONSES_LISTE = {
    401: {"description": "CONNEXION_EXPIREE : jeton absent ou invalide, session révoquée, profil absent"},
    403: {"description": "ACCES_REFUSE (non administrateur), EMAIL_ABSENT ou COMPTE_DESACTIVE"},
    422: {"description": "REQUETE_INVALIDE : `tri`, `sens`, `q` ou `cursor` invalide"},
    503: {"description": "SERVICE_INDISPONIBLE (base de données) ou AUTH_INDISPONIBLE"},
}


REPONSES_MATIERES = {c: v for c, v in REPONSES_LISTE.items() if c != 422}


@router.get("/admin/documents", response_model=DocumentListe, responses=REPONSES_LISTE)
async def lister_documents(
    tri: Annotated[
        Literal["nom", "matiere", "importe_le", "statut"] | None,
        Query(description="Clé de tri (défaut : importe_le)"),
    ] = None,
    sens: Annotated[
        Literal["asc", "desc"] | None,
        Query(description="Sens du tri (défaut : desc pour importe_le, asc sinon)"),
    ] = None,
    q: Annotated[
        str | None,
        Query(max_length=100, description="Recherche sur le nom du Document et de la Matière"),
    ] = None,
    cursor: Annotated[
        str | None, Query(max_length=service.LONGUEUR_MAX_CURSEUR, description="Curseur opaque")
    ] = None,
    _: dict = Depends(exiger_administrateur),
    connexion: AsyncConnection = Depends(unite_de_travail, scope="function"),
):
    """Liste paginée par curseur (20 par page) des Documents, hors suppression en cours."""
    return await service.lister_documents(connexion, tri=tri, sens=sens, q=q, curseur=cursor)


@router.get("/admin/matieres", response_model=list[MatiereReponse], responses=REPONSES_MATIERES)
async def lister_matieres(
    _: dict = Depends(exiger_administrateur),
    connexion: AsyncConnection = Depends(unite_de_travail, scope="function"),
):
    """Toutes les Matières avec leur nombre de Documents, triées par nom (casse et accents ignorés)."""
    return await service.lister_matieres(connexion)


# --------------------------------------------------------------------------- détail, modification, quarantaine

REPONSES_DETAIL = {
    c: v for c, v in REPONSES_RELANCE.items() if c not in (409,)
}  # 401, 403, 404 DOCUMENT_INTROUVABLE, 503
REPONSES_MODIFICATION = {
    **REPONSES_DETAIL,
    422: {
        "description": "REQUETE_INVALIDE : champ inconnu ou interdit (`hash_sha256`, `format`, `etat`, …), "
        "valeur invalide, corps vide ou `null` pour `nom`, `matiere`, `categorie`, sans écriture"
    },
}
REPONSES_RENOMMAGE = {
    401: REPONSES_RELANCE[401],
    403: REPONSES_RELANCE[403],
    404: {"description": "MATIERE_INTROUVABLE"},
    409: {"description": "MATIERE_EXISTANTE : une autre Matière porte ce nom (casse et accents ignorés)"},
    422: {"description": "REQUETE_INVALIDE : nom vide, de plus de 100 caractères ou champ inconnu"},
    503: REPONSES_RELANCE[503],
}
REPONSES_DECISION = {
    **REPONSES_DETAIL,
    404: {
        "description": "DOCUMENT_INTROUVABLE (Document inconnu) ou PASSAGE_INTROUVABLE (passage inconnu ou "
        "d'un autre Document)"
    },
    409: {
        "description": "PASSAGE_OBSOLETE : tentative dépassée, passage déjà traité ou Document en suppression ; "
        "rien n'est écrit"
    },
}


@router.get("/admin/documents/{document_id}", response_model=DocumentDetail, responses=REPONSES_DETAIL)
async def detail_document(
    document_id: uuid.UUID,
    _: dict = Depends(exiger_administrateur),
    connexion: AsyncConnection = Depends(unite_de_travail, scope="function"),
):
    """Fiche complète d'un Document : format, taille, pages, Matière, indexation, `contenu_suspect`, quarantaine."""
    return await service.detail_document(connexion, document_id)


@router.patch(
    "/admin/documents/{document_id}", response_model=DocumentDetail, responses=REPONSES_MODIFICATION
)
async def modifier_document(
    document_id: uuid.UUID,
    corps: ModificationDocument,
    request: Request,
    _: dict = Depends(exiger_administrateur),
):
    """Modifie nom, Matière (existante ou créée), Catégorie ou description ; aucune réindexation, aucun fichier
    ni passage touché ; possible pendant une indexation."""
    return await service.modifier_document(request.app.state.pool, document_id, corps)


@router.patch("/admin/matieres/{matiere_id}", response_model=MatiereReponse, responses=REPONSES_RENOMMAGE)
async def renommer_matiere(
    matiere_id: uuid.UUID,
    corps: RenommageMatiere,
    request: Request,
    _: dict = Depends(exiger_administrateur),
):
    """Renomme une Matière : le nouveau nom s'applique à tous ses Documents (une seule ligne `matieres`)."""
    return await service.renommer_matiere(request.app.state.pool, matiere_id, corps.nom)


@router.get(
    "/admin/documents/{document_id}/passages-en-quarantaine",
    response_model=PassagesEnQuarantaine,
    responses=REPONSES_DETAIL,
)
async def passages_en_quarantaine(
    document_id: uuid.UUID,
    _: dict = Depends(exiger_administrateur),
    connexion: AsyncConnection = Depends(unite_de_travail, scope="function"),
):
    """Passages en quarantaine de la tentative courante (texte tronqué à 1 000 caractères)."""
    return await service.passages_en_quarantaine(connexion, document_id)


@router.post(
    "/admin/documents/{document_id}/passages/{passage_id}/autoriser",
    response_model=DocumentDetail,
    responses=REPONSES_DECISION,
)
async def autoriser_passage(
    document_id: uuid.UUID,
    passage_id: uuid.UUID,
    request: Request,
    _: dict = Depends(exiger_administrateur),
):
    """Autorise un passage en quarantaine (il redevient interrogeable) ; renvoie la fiche à jour."""
    return await service.autoriser_passage(request.app.state.pool, document_id, passage_id)


@router.delete(
    "/admin/documents/{document_id}/passages/{passage_id}",
    response_model=DocumentDetail,
    responses=REPONSES_DECISION,
)
async def retirer_passage(
    document_id: uuid.UUID,
    passage_id: uuid.UUID,
    request: Request,
    _: dict = Depends(exiger_administrateur),
):
    """Retire (supprime) un passage en quarantaine ; renvoie la fiche à jour."""
    return await service.retirer_passage(request.app.state.pool, document_id, passage_id)


# --------------------------------------------------------------------------- suppression

REPONSES_SUPPRESSION = {
    c: v for c, v in REPONSES_RELANCE.items() if c != 409
}  # 401, 403, 404 DOCUMENT_INTROUVABLE (identifiant inconnu), 503
REPONSES_SUPPRESSION[404] = {"description": "DOCUMENT_INTROUVABLE : identifiant inconnu (ou déjà supprimé)"}


@router.delete(
    "/admin/documents/{document_id}",
    status_code=204,
    response_class=Response,
    responses=REPONSES_SUPPRESSION,
)
async def supprimer_document(
    document_id: uuid.UUID,
    request: Request,
    taches: BackgroundTasks,
    _: dict = Depends(exiger_administrateur),
):
    """Supprime définitivement un Document, quel que soit son statut (idempotent tant que la suppression dure).

    `204` dès que les transactions 1 (`suppression_en_cours`) et 2 (passages et indexation) ont réussi : le
    Document disparaît de la liste et son détail répond `404`. La purge de Storage (`documents/<id>/`) et la
    suppression de la ligne s'achèvent en arrière-plan, réessayées par le balayage en cas d'échec. La
    suppression gagne sur une indexation en cours."""
    await service.poser_suppression(request.app.state.pool, document_id)
    taches.add_task(_achever_suppression, request.app.state.indexeur, document_id)
    return Response(status_code=204)


async def _achever_suppression(indexeur, document_id: uuid.UUID) -> None:
    """Tâche de fond : ne lève jamais (le balayage reprend une suppression inachevée)."""
    try:
        await indexeur.achever_suppression(document_id)
    except Exception as exc:
        journal.warning("Achèvement de la suppression en échec : %s", type(exc).__name__)
