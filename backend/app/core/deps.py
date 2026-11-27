"""Dépendances FastAPI : pool de connexions et unité de travail."""

import logging
import time
from collections.abc import AsyncIterator

from fastapi import Depends, Request
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.core.errors import ErreurApplicative
from app.core.jeton import IdentiteJeton, auth_indisponible, connexion_expiree
from app.ports.session_auth import EtatSession

journal = logging.getLogger("app.session")

TAILLE_MAX_POOL = 5
DELAI_POOL_SECONDES = 5


def creer_pool(dsn: str) -> AsyncConnectionPool:
    """Pool asynchrone (5 connexions au plus, 5 s d'attente), ouvert par le lifespan."""
    return AsyncConnectionPool(
        dsn,
        min_size=1,
        max_size=TAILLE_MAX_POOL,
        timeout=DELAI_POOL_SECONDES,
        kwargs={"row_factory": dict_row},
        open=False,
    )


async def unite_de_travail(request: Request) -> AsyncIterator[AsyncConnection]:
    """Connexion et transaction : validée à la fin de la requête, annulée en cas d'exception.

    Les requêtes doivent toujours être paramétrées (`execute(sql, params)`).
    """
    async with request.app.state.pool.connection() as connexion:
        async with connexion.transaction():
            yield connexion


def jeton_de_requete(request: Request) -> str:
    """Jeton `Bearer` de la requête déjà authentifiée (vérification périodique d'un flux en cours, AR-31) ; jamais journalisé."""
    _, _, jeton = request.headers.get("authorization", "").partition(" ")
    return jeton.strip()


def expiration_du_jeton(jeton: str) -> float | None:
    """Claim `exp` (secondes Unix) d'un jeton DÉJÀ vérifié à l'ouverture de la requête (lecture sans vérification de signature,
    seulement pour la vérification périodique d'un flux) ; `None` si absent ou illisible."""
    import jwt

    try:
        exp = jwt.decode(jeton, options={"verify_signature": False, "verify_exp": False}).get("exp")
    except Exception:
        return None
    return float(exp) if isinstance(exp, (int, float)) and not isinstance(exp, bool) else None


async def identite_verifiee(request: Request) -> IdentiteJeton:
    """Jeton local puis session Supabase (étapes 1 et 2 de la chaîne d'authentification).

    1. Signature locale du jeton : `401 CONNEXION_EXPIREE` sinon ; jeton valide sans adresse
       e-mail principale utilisable (compte GitHub à e-mail masqué) : `403 EMAIL_ABSENT`,
       avant tout appel de session et toute écriture.
    2. Session encore active côté Supabase, vérifiée à chaque requête (sans cache) :
       révoquée = `401 CONNEXION_EXPIREE` ; pas de réponse ou erreur = `503 AUTH_INDISPONIBLE`.
    Le profil et le statut du compte sont contrôlés ensuite par `profil_actif`.
    """
    valeur = request.headers.get("authorization", "")
    schema, _, jeton = valeur.partition(" ")
    if schema.lower() != "bearer" or not jeton.strip():
        raise connexion_expiree()
    jeton = jeton.strip()
    identite = await request.app.state.verificateur.verifier(jeton)

    debut = time.perf_counter()
    etat = EtatSession.INDISPONIBLE  # par défaut : échec fermé
    try:
        resultat = await request.app.state.session_auth.verifier(jeton)
        if isinstance(resultat, EtatSession):
            etat = resultat
    except Exception as exc:  # CancelledError n'est pas interceptée
        journal.error("Vérification de session en échec : %s", type(exc).__name__)
    finally:
        # Durée et issue seulement : ni jeton, ni e-mail, ni IP, ni identifiant de session.
        journal.info(
            "verification_session",
            extra={
                "duree_ms": round((time.perf_counter() - debut) * 1000, 1),
                "etat": etat.value,
            },
        )
    if etat is EtatSession.REVOQUEE:
        raise connexion_expiree()
    if etat is not EtatSession.VALIDE:
        raise auth_indisponible()  # échec fermé
    return identite


async def profil_actif(
    identite: IdentiteJeton = Depends(identite_verifiee),
    connexion: AsyncConnection = Depends(unite_de_travail, scope="function"),
) -> dict:
    """Profil lu à chaque requête (étapes 3 et 4) : absent = 401, désactivé = 403."""
    from app.modules.auth import service  # import local : le module auth dépend de ce module

    return await service.profil_actif(connexion, identite)


def _exiger_role_administrateur(profil: dict) -> dict:
    if profil["role"] != "administrateur":
        raise ErreurApplicative("ACCES_REFUSE", "Accès refusé.", 403)
    return profil


async def exiger_administrateur(profil: dict = Depends(profil_actif)) -> dict:
    """Profil de l'Administrateur ; `403 ACCES_REFUSE` sinon. Le rôle est lu dans `profils`."""
    return _exiger_role_administrateur(profil)


async def exiger_etudiant(profil: dict = Depends(profil_actif)) -> dict:
    """Profil de l'Étudiant actif ; `403 ACCES_REFUSE` pour l'Administrateur (compte désactivé : `COMPTE_DESACTIVE`)."""
    if profil["role"] != "etudiant":
        raise ErreurApplicative("ACCES_REFUSE", "Accès refusé.", 403)
    return profil


async def exiger_administrateur_court(
    request: Request, identite: IdentiteJeton = Depends(identite_verifiee)
) -> dict:
    """Même contrôle que `exiger_administrateur`, sans garder de connexion pendant la requête.

    Pour les routes longues (envoi de fichier) : la connexion de contrôle est rendue au pool avant
    que le corps ne soit lu, afin que des envois simultanés ne saturent pas le pool (5 connexions).
    """
    from app.modules.auth import service

    async with request.app.state.pool.connection() as connexion:
        async with connexion.transaction():
            profil = await service.profil_actif(connexion, identite)
    return _exiger_role_administrateur(profil)


async def exiger_etudiant_court(request: Request, identite: IdentiteJeton = Depends(identite_verifiee)) -> dict:
    """Même contrôle que `exiger_etudiant`, sans garder de connexion pendant la requête.

    Pour la route d'envoi d'une question : la connexion de contrôle est rendue au pool avant la réécriture (appel au
    petit modèle de plus de 30 s au pire), pour que des envois simultanés ne saturent pas le pool (5 connexions).
    """
    from app.modules.auth import service

    async with request.app.state.pool.connection() as connexion:
        async with connexion.transaction():
            profil = await service.profil_actif(connexion, identite)
    if profil["role"] != "etudiant":
        raise ErreurApplicative("ACCES_REFUSE", "Accès refusé.", 403)
    return profil


def env_est_production(settings) -> bool:
    """`ENV=production` d'après la configuration OU la variable d'environnement (casse et blancs normalisés)."""
    import os

    return bool(settings.est_production) or os.environ.get("ENV", "").strip().strip("\"'").strip().lower() == "production"


def refuser_simules_en_production(est_production: bool, **adaptateurs: object) -> None:
    """Story 7.3 (AR-60) : aucun adaptateur simulé (`app/adapters/simules/`) n'est sélectionnable quand `ENV=production`.

    Appelée au démarrage par `creer_application` avec les adaptateurs injectés (les simulateurs ne sont jamais construits par défaut) :
    lève `RuntimeError` (démarrage refusé) en nommant les ports concernés, jamais une valeur de configuration."""
    if not est_production:
        return
    from app.adapters.simules import est_simule

    simules = sorted(nom for nom, adaptateur in adaptateurs.items() if adaptateur is not None and est_simule(adaptateur))
    if simules:
        raise RuntimeError("ENV=production : adaptateur simulé refusé pour " + ", ".join(simules))
