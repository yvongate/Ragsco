"""Vérification locale du jeton d'accès Supabase (JWT signé de façon asymétrique).

Contrôles : signature (clé publique du JWKS de Supabase, mis en cache), `alg` dans une liste
fermée, `iss`, `aud`, `exp` et `sub`. Aucune valeur du jeton n'est jamais journalisée.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx
import jwt
from jwt import PyJWK

from app.core.errors import ErreurApplicative

journal = logging.getLogger("app.jeton")

# Liste fermée : asymétriques seulement (ni `none`, ni HS*).
ALGORITHMES_AUTORISES = ("ES256", "RS256")
AUDIENCE = "authenticated"
DELAI_RECUPERATION_SECONDES = 5.0
# Au plus une récupération forcée (kid inconnu) par intervalle : un jeton forgé ne doit pas
# transformer le service en relais de requêtes vers Supabase.
INTERVALLE_RECHARGE_MIN_SECONDES = 30.0
# Marge d'horloge tolérée entre Supabase et ce serveur (exp, nbf, iat).
MARGE_HORLOGE_SECONDES = 10


@dataclass(frozen=True)
class IdentiteJeton:
    id: uuid.UUID
    email: str
    nom: str | None
    # Informations de vérification d'identité : jamais un rôle (il vient de `profils`).
    email_verifie: bool = False
    fournisseur: str | None = None


def connexion_expiree() -> ErreurApplicative:
    return ErreurApplicative("CONNEXION_EXPIREE", "Jeton absent ou invalide.", 401)


def email_absent() -> ErreurApplicative:
    # Message technique, non destiné à l'affichage : le texte français vient du frontend.
    return ErreurApplicative("EMAIL_ABSENT", "Adresse e-mail principale absente du jeton.", 403)


def auth_indisponible() -> ErreurApplicative:
    return ErreurApplicative("AUTH_INDISPONIBLE", "Authentification indisponible.", 503, 5)


class VerificateurJeton:
    def __init__(
        self,
        supabase_url: str,
        ttl_secondes: int = 600,
        recuperer: Callable[[], Awaitable[dict]] | None = None,
    ) -> None:
        base = supabase_url.rstrip("/")
        self.emetteur = f"{base}/auth/v1"
        self.url_jwks = f"{base}/auth/v1/.well-known/jwks.json"
        self._ttl = ttl_secondes
        self._recuperer = recuperer or self._recuperer_http
        self._cles: dict[str, PyJWK] = {}
        self._expire_a = 0.0
        self._derniere_recuperation = float("-inf")
        self._dernier_echec = False
        self._verrou = asyncio.Lock()

    async def _recuperer_http(self) -> dict:
        async with httpx.AsyncClient(timeout=DELAI_RECUPERATION_SECONDES) as client:
            reponse = await client.get(self.url_jwks)
            reponse.raise_for_status()
            return reponse.json()

    @staticmethod
    def _algorithme_de(brut: dict) -> str | None:
        """Algorithme d'une clé du JWKS, ou None si elle n'est pas utilisable.

        Sans champ `alg`, il se déduit du type de clé ; PyJWT contrôle l'appariement au décodage.
        """
        alg = brut.get("alg")
        if alg is not None:
            return alg if alg in ALGORITHMES_AUTORISES else None
        if brut.get("kty") == "EC" and brut.get("crv") == "P-256":
            return "ES256"
        if brut.get("kty") == "RSA":
            return "RS256"
        return None

    async def _recharger(self) -> None:
        maintenant = time.monotonic()
        self._derniere_recuperation = maintenant  # horodate aussi les échecs
        try:
            jeu = await self._recuperer()
            cles: dict[str, tuple[PyJWK, str]] = {}
            for brut in jeu["keys"]:
                try:
                    alg = self._algorithme_de(brut)
                    if alg and isinstance(brut.get("kid"), str) and brut["kid"]:
                        cles[brut["kid"]] = (PyJWK.from_dict({**brut, "alg": alg}), alg)
                except Exception:  # clé mal formée : ignorée, les autres restent utilisables
                    journal.warning("Clé JWKS ignorée")
            if not cles:
                raise ValueError("aucune clé utilisable")
        except Exception as exc:  # réseau, JSON, structure, jeu vide : échec fermé
            journal.error("JWKS indisponible", exc_info=exc)
            self._dernier_echec = True
            raise auth_indisponible() from None
        self._dernier_echec = False
        self._cles = cles
        self._expire_a = maintenant + self._ttl

    async def _cle(self, kid: str) -> tuple[PyJWK, str]:
        async with self._verrou:
            maintenant = time.monotonic()
            expire = maintenant >= self._expire_a
            if expire or kid not in self._cles:
                recent = maintenant - self._derniere_recuperation < INTERVALLE_RECHARGE_MIN_SECONDES
                if self._dernier_echec and recent:
                    raise auth_indisponible()  # échec rapide, sans attendre Supabase
                if expire or not recent:
                    await self._recharger()  # TTL échu, ou rotation de clé possible
            cle = self._cles.get(kid)
        if cle is None:
            raise connexion_expiree()
        return cle

    async def verifier(self, jeton: str) -> IdentiteJeton:
        try:
            entete = jwt.get_unverified_header(jeton)
        except jwt.PyJWTError:
            raise connexion_expiree() from None
        alg, kid = entete.get("alg"), entete.get("kid")
        if alg not in ALGORITHMES_AUTORISES or not isinstance(kid, str) or not kid:
            raise connexion_expiree()
        cle, alg_cle = await self._cle(kid)
        if alg != alg_cle:
            raise connexion_expiree()
        try:
            claims = jwt.decode(
                jeton,
                cle.key,
                algorithms=[alg],
                audience=AUDIENCE,
                issuer=self.emetteur,
                leeway=MARGE_HORLOGE_SECONDES,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
            identifiant = uuid.UUID(str(claims["sub"]))
        except (jwt.PyJWTError, ValueError):
            journal.info("Jeton refusé")
            raise connexion_expiree() from None
        email = claims.get("email")
        if not isinstance(email, str) or not email.strip() or "\x00" in email:
            raise email_absent()
        metadonnees = claims.get("user_metadata")
        nom = None
        if isinstance(metadonnees, dict):
            # GitHub : `full_name` ou `name` (nom affiché), à défaut `user_name` (login).
            for cle in ("full_name", "name", "user_name"):
                candidat = metadonnees.get(cle)
                if isinstance(candidat, str) and candidat.replace("\x00", "").strip():
                    nom = candidat.replace("\x00", "").strip()[:200]
                    break
        return IdentiteJeton(
            identifiant,
            email.strip()[:320],
            nom,
            self._email_verifie(claims),
            self._fournisseur(claims),
        )

    @staticmethod
    def _email_verifie(claims: dict) -> bool:
        """Vrai seulement si `email_verified` vaut exactement true (claim, sinon user_metadata)."""
        valeur = claims.get("email_verified")
        if valeur is None and isinstance(claims.get("user_metadata"), dict):
            valeur = claims["user_metadata"].get("email_verified")
        return valeur is True

    @staticmethod
    def _fournisseur(claims: dict) -> str | None:
        """Fournisseur d'identité posé par Supabase (`app_metadata.provider`)."""
        metadonnees = claims.get("app_metadata")
        if isinstance(metadonnees, dict) and isinstance(metadonnees.get("provider"), str):
            return metadonnees["provider"]
        return None
