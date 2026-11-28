from fastapi import APIRouter, Depends, Request, Response
from psycopg import AsyncConnection

from app.core.deps import exiger_administrateur, identite_verifiee, profil_actif, unite_de_travail
from app.core.errors import ErreurApplicative
from app.core.jeton import IdentiteJeton
from app.modules.auth import service
from app.modules.auth.schemas import ModeAffichageEntree, ProfilReponse

# Réponses communes des routes protégées (chaîne jeton, session, profil, statut).
REPONSES_PROTEGEES = {
    401: {"description": "CONNEXION_EXPIREE : jeton absent ou invalide, session révoquée, profil absent"},
    403: {"description": "EMAIL_ABSENT (jeton sans e-mail principal) ou COMPTE_DESACTIVE"},
    503: {"description": "AUTH_INDISPONIBLE (Supabase Auth) ou SERVICE_INDISPONIBLE (base de données)"},
}

def _avec_limites(request: Request, profil: dict) -> dict:
    return {**profil, "longueur_max_question": request.app.state.settings.longueur_max_question}


router = APIRouter(tags=["auth"])
router_admin = APIRouter(tags=["admin"])


@router.post(
    "/me",
    response_model=ProfilReponse,
    responses={
        **REPONSES_PROTEGEES,
        201: {"model": ProfilReponse, "description": "Profil créé"},
        401: {"description": "CONNEXION_EXPIREE : jeton absent ou invalide, session révoquée"},
        429: {"description": "RATE_LIMITED"},
    },
)
async def creer_ou_retrouver_profil(
    request: Request,
    reponse: Response,
    identite: IdentiteJeton = Depends(identite_verifiee),
    # Portée « function » : la transaction est validée avant l'envoi de la réponse.
    connexion: AsyncConnection = Depends(unite_de_travail, scope="function"),
):
    """Crée le profil Étudiant à la première connexion (201), sinon le renvoie (200)."""
    reglages = request.app.state.settings
    # Toutes les lignes de l'en-tête, jointes comme le ferait un proxy : une ligne fournie
    # par le client ne doit pas décaler le rang de confiance.
    entetes_ip = ",".join(request.headers.getlist("x-forwarded-for"))
    ip = service.extraire_ip(entetes_ip, reglages.proxy_rang_ip)
    resultat = await service.connecter(
        connexion,
        identite,
        ip,
        reglages.sel_ip,
        request.app.state.limite_creation_profil,
        reglages.admin_email,
        pool=request.app.state.pool,
    )
    if resultat.cree:
        reponse.status_code = 201
    return _avec_limites(request, resultat.profil)


@router.get(
    "/me",
    response_model=ProfilReponse,
    responses=REPONSES_PROTEGEES,
)
async def lire_mon_profil(request: Request, profil: dict = Depends(profil_actif)):
    """Profil de la personne authentifiée, rôle compris (aucune écriture)."""
    return _avec_limites(request, profil)


@router.patch(
    "/me",
    response_model=ProfilReponse,
    responses={
        **REPONSES_PROTEGEES,
        422: {"description": "REQUETE_INVALIDE : valeur hors énumération, champ inconnu ou corps vide"},
    },
)
async def modifier_mon_profil(
    request: Request,
    corps: ModeAffichageEntree,
    identite: IdentiteJeton = Depends(identite_verifiee),
    _: dict = Depends(profil_actif),  # profil existant et actif, sinon refus sans écriture
    connexion: AsyncConnection = Depends(unite_de_travail, scope="function"),
):
    """Change le mode d'affichage (seul champ modifiable) ; renvoie le profil à jour."""
    return _avec_limites(request, await service.modifier_mode_affichage(connexion, identite, corps.mode_affichage))


@router.post(
    "/me/information-vue",
    status_code=204,
    responses=REPONSES_PROTEGEES,
)
async def marquer_information_vue(
    identite: IdentiteJeton = Depends(identite_verifiee),
    _: dict = Depends(profil_actif),  # profil existant et actif, sinon refus sans écriture
    connexion: AsyncConnection = Depends(unite_de_travail, scope="function"),
) -> Response:
    """Enregistre que l'information de première connexion a été vue (sans corps, idempotent)."""
    await service.marquer_information_vue(connexion, identite)
    return Response(status_code=204)


@router.delete(
    "/me",
    status_code=204,
    response_class=Response,
    responses={
        **REPONSES_PROTEGEES,
        204: {"description": "Compte, Sessions et évaluations supprimés, utilisateur d'authentification supprimé"},
        409: {"description": "ADMIN_NON_SUPPRIMABLE : le compte de l'Administrateur ne peut pas être supprimé par ce parcours"},
        422: {"description": "REQUETE_INVALIDE : tout paramètre de requête ou corps reçu (rien n'est supprimé)"},
        503: {
            "description": "AUTH_INDISPONIBLE : l'étape d'authentification a échoué ALORS QUE les données sont déjà effacées "
            "(un nouvel appel, jeton encore valide, la termine et répond 204) ; SERVICE_INDISPONIBLE (base de données, rien supprimé)"
        },
    },
)
async def supprimer_mon_compte(request: Request, identite: IdentiteJeton = Depends(identite_verifiee)) -> Response:
    """Supprime le compte de la personne authentifiée et toutes ses données (story 8.1) : Sessions, messages, résumés, évaluations
    et références de sources, profil, compteur par Étudiant, puis utilisateur d'authentification. Aucun paramètre ni corps ; l'identifiant
    vient du jeton. Réservé aux Étudiants actifs (l'Administrateur reçoit `409 ADMIN_NON_SUPPRIMABLE`). Répondre `204` aussi quand le
    profil est déjà absent termine l'étape d'authentification d'une suppression interrompue."""
    if request.query_params or await request.body():
        raise ErreurApplicative("REQUETE_INVALIDE", "Requête invalide.", 422)
    await service.supprimer_compte(
        request.app.state.pool, request.app.state.auth_admin, identite.id, sel=request.app.state.settings.sel_ip
    )
    return Response(status_code=204)


@router_admin.get(
    "/admin/acces",
    status_code=204,
    responses={
        **REPONSES_PROTEGEES,
        403: {"description": "ACCES_REFUSE (non administrateur) ou COMPTE_DESACTIVE"},
    },
)
async def verifier_acces_administrateur(_: dict = Depends(exiger_administrateur)) -> Response:
    """Garde d'accès de l'espace d'administration : 204 pour l'Administrateur seulement."""
    return Response(status_code=204)
