from fastapi import APIRouter, Depends, Query, Request, Response
from psycopg import AsyncConnection

from app.core.errors import ErreurApplicative, reponse_erreur
from app.core.deps import exiger_etudiant, exiger_etudiant_court, unite_de_travail
from app.modules.sessions import service
from app.modules.sessions.schemas import (
    EvaluationEntree,
    EvaluationReponse,
    HistoriqueSupprimeReponse,
    MessagesReponse,
    RenommageEntree,
    SessionReponse,
    SessionResume,
    SessionsReponse,
)

router = APIRouter(tags=["sessions"])

REPONSES_SESSIONS = {
    401: {"description": "CONNEXION_EXPIREE : jeton absent ou invalide, session révoquée, profil absent"},
    403: {"description": "ACCES_REFUSE (Administrateur), EMAIL_ABSENT ou COMPTE_DESACTIVE"},
    503: {"description": "AUTH_INDISPONIBLE (Supabase Auth) ou SERVICE_INDISPONIBLE (base de données)"},
}


@router.post(
    "/sessions",
    status_code=201,
    response_model=SessionReponse,
    responses=REPONSES_SESSIONS,
)
async def creer_session(
    profil: dict = Depends(exiger_etudiant),
    connexion: AsyncConnection = Depends(unite_de_travail, scope="function"),
):
    """Crée une Session vide pour l'Étudiant authentifié (le propriétaire vient du jeton, sans corps)."""
    return await service.creer_session(connexion, profil["id"])


@router.get(
    "/sessions",
    response_model=SessionsReponse,
    responses={
        **REPONSES_SESSIONS,
        422: {"description": "REQUETE_INVALIDE : `limite` hors 1..100, `curseur` invalide ou `q` de plus de 100 caractères"},
    },
)
async def lister_sessions(
    limite: int = Query(30, ge=1, le=100),
    curseur: str | None = Query(None, max_length=200),
    q: str | None = Query(
        None,
        max_length=1000,
        description="Recherche (story 4.6) : titre ET contenu des messages, casse et accents ignorés, 100 caractères au plus "
        "après retrait des espaces de bord ; vide ou absent = liste complète. Jamais journalisé.",
    ),
    profil: dict = Depends(exiger_etudiant),
    connexion: AsyncConnection = Depends(unite_de_travail),
):
    """Sessions de l'appelant ayant au moins une question, de la plus récente à la plus ancienne (`maj_le`, `id`
    décroissants), `{items, next_cursor}`. `curseur` est opaque ; seul le propriétaire du jeton est lu. Avec `q` (story 4.6),
    seules les sessions de l'appelant dont le titre ou un message correspond sont renvoyées, avec le même tri et la même
    pagination."""
    texte = (q or "").strip()
    if texte:
        return await service.rechercher_sessions(connexion, profil["id"], texte, limite, curseur)
    return await service.lister_sessions(connexion, profil["id"], limite, curseur)


@router.patch(
    "/sessions/{session_id}",
    response_model=SessionResume,
    responses={
        **REPONSES_SESSIONS,
        404: {"description": "SESSION_INTROUVABLE : Session d'autrui, supprimée, inconnue ou mal formée (jamais 403 ni 422)"},
        422: {"description": "REQUETE_INVALIDE : titre vide ou de plus de 80 caractères (`details.champ = titre`), champ inconnu"},
    },
)
async def renommer_session(
    session_id: str,
    corps: RenommageEntree,
    profil: dict = Depends(exiger_etudiant),
    connexion: AsyncConnection = Depends(unite_de_travail),
):
    """Renomme la Session de l'appelant (story 4.5) ; `maj_le` reste inchangé. Le propriétaire vient du jeton."""
    return await service.renommer_session(
        connexion, profil["id"], service.lire_identifiant_session(session_id), corps.titre
    )


@router.delete(
    "/sessions/{session_id}",
    status_code=204,
    response_class=Response,
    responses={
        **REPONSES_SESSIONS,
        204: {"description": "Session supprimée avec ses messages, ses Sources citées et son résumé"},
        404: {"description": "SESSION_INTROUVABLE : Session d'autrui, supprimée, inconnue ou mal formée (jamais 403 ni 422)"},
    },
)
async def supprimer_session(
    session_id: str,
    profil: dict = Depends(exiger_etudiant),
    connexion: AsyncConnection = Depends(unite_de_travail),
):
    """Supprime la Session de l'appelant (story 4.7), en une transaction ; le propriétaire vient du jeton. Un second appel
    donne `404 SESSION_INTROUVABLE`."""
    await service.supprimer_session(connexion, profil["id"], service.lire_identifiant_session(session_id))
    return Response(status_code=204)


@router.delete(
    "/me/sessions",
    response_model=HistoriqueSupprimeReponse,
    responses={
        **REPONSES_SESSIONS,
        422: {"description": "REQUETE_INVALIDE : tout paramètre de requête ou corps reçu (aucune écriture)"},
    },
)
async def supprimer_historique(
    request: Request,
    profil: dict = Depends(exiger_etudiant),
    connexion: AsyncConnection = Depends(unite_de_travail),
):
    """Supprime TOUTES les Sessions de l'appelant (story 4.8) en une transaction : `{supprimees: N}`. Aucun paramètre ni corps
    n'est accepté (la route ne peut pas devenir une suppression filtrée) ; le propriétaire vient du jeton."""
    if request.query_params or await request.body():
        raise ErreurApplicative("REQUETE_INVALIDE", "Requête invalide.", 422)
    supprimees = await service.supprimer_toutes_les_sessions(
        profil["id"], connexion, sel=request.app.state.settings.sel_ip
    )
    return HistoriqueSupprimeReponse(supprimees=supprimees)


@router.get(
    "/sessions/{session_id}/messages",
    response_model=MessagesReponse,
    responses={
        **REPONSES_SESSIONS,
        404: {"description": "SESSION_INTROUVABLE : Session d'autrui, supprimée, inconnue ou mal formée (jamais 403 ni 422)"},
        422: {"description": "REQUETE_INVALIDE : `limite` hors 1..100 ou `avant` invalide"},
    },
)
async def lister_messages(
    session_id: str,
    request: Request,
    limite: int = Query(50, ge=1, le=100),
    avant: str | None = Query(None, max_length=300),
    profil: dict = Depends(exiger_etudiant),
    connexion: AsyncConnection = Depends(unite_de_travail),
):
    """Page de la conversation de la Session de l'appelant : les `limite` derniers messages visibles (ni `en_generation`
    ni `masquee`), chronologiques, `{items, next_cursor}` ; `avant` (opaque, `next_cursor` de la page précédente) demande la
    page plus ancienne. Une page commence toujours par une question.

    Story 3.13 : au début de la lecture, les réponses de cette Session `en_generation` depuis plus de 5 minutes (valeur en
    configuration) sont reclassées `erreur` (panne avec « Renvoyer »), conditionné à la Session du propriétaire."""
    identifiant = service.lire_identifiant_session(session_id)
    delai = request.app.state.settings.generation_orpheline_secondes
    return await service.page_messages(connexion, profil["id"], identifiant, limite, avant, delai)


@router.put(
    "/sessions/{session_id}/messages/{message_id}/evaluation",
    response_model=EvaluationReponse,
    responses={
        **REPONSES_SESSIONS,
        404: {
            "description": "SESSION_INTROUVABLE (Session d'autrui, inconnue ou mal formée) ou MESSAGE_INTROUVABLE "
            "(message inconnu, d'une autre Session ou question de l'Étudiant)"
        },
        409: {"description": "REGENERATION_IMPOSSIBLE : réponse en génération ou masquée (non évaluable)"},
        422: {"description": "REQUETE_INVALIDE : valeur hors `positive`, `negative`, `null`"},
    },
)
async def evaluer_message(
    session_id: str,
    message_id: str,
    corps: EvaluationEntree,
    profil: dict = Depends(exiger_etudiant),
    connexion: AsyncConnection = Depends(unite_de_travail),
):
    """Pose ou retire (`null`) l'évaluation d'une réponse de la Session de l'appelant ; idempotent. Lisible seulement par
    le propriétaire (via `GET …/messages`) : aucune route d'administration ne la renvoie."""
    return await service.evaluer_message(
        connexion,
        profil["id"],
        service.lire_identifiant_session(session_id),
        service.lire_identifiant_message(message_id),
        corps.evaluation,
    )


EN_TETES_IMAGE = {
    "Cache-Control": "private, max-age=300",
    "X-Content-Type-Options": "nosniff",
    "Content-Disposition": "inline",
}


@router.get(
    "/sessions/{session_id}/sources/{source_id}/image",
    response_class=Response,
    responses={
        **REPONSES_SESSIONS,
        200: {"description": "Image WebP de la page citée par la Source", "content": {"image/webp": {}}},
        404: {"description": "IMAGE_INTROUVABLE : toute situation non servable, cause jamais révélée"},
    },
)
async def lire_image_source(
    session_id: str,
    source_id: str,
    request: Request,
    # Aucune connexion gardée pendant la lecture du Storage : la Source est vérifiée en une connexion courte.
    profil: dict = Depends(exiger_etudiant_court),
):
    """Image de la page citée par une Source d'une réponse `ok` de la Session de l'appelant. Seules la Session et la
    Source viennent du chemin : le numéro de page est lu dans `sources_citees`, aucune URL signée n'est générée."""
    try:
        contenu = await service.lire_image_de_source(
            request.app.state.pool, request.app.state.file_storage, profil["id"], session_id, source_id
        )
    except ErreurApplicative as exc:  # 404 / 503 : jamais mis en cache, mêmes en-têtes pour toutes les causes
        reponse = reponse_erreur(exc.statut, exc.code, exc.message, exc.retry_after, exc.details)
        reponse.headers["Cache-Control"] = "no-store"
        return reponse
    return Response(content=contenu, media_type="image/webp", headers=EN_TETES_IMAGE)
