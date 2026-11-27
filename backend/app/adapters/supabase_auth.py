"""Adaptateur Supabase Auth du port `SessionAuth`.

Appelle `GET {SUPABASE_URL}/auth/v1/user` avec le jeton de la personne. 200 = session valide.
Un 401 ou 403 n'est lu comme « session révoquée » que si le `error_code` du corps JSON le dit
(`session_not_found`, `user_not_found`, `bad_jwt`, `session_expired`) : tout autre refus (clé `apikey`
invalide, code inconnu, corps illisible) est une panne de configuration, donc INDISPONIBLE, pour ne pas
déconnecter tout le monde. Délai dépassé, 5xx et erreur réseau : INDISPONIBLE (échec fermé).
Le journal ne contient jamais le jeton, la clé, l'URL ni la trace d'une exception.
"""

import asyncio
import logging
import re

import httpx

from app.ports.session_auth import EtatSession

journal = logging.getLogger("app.session")

DELAI_SECONDES = 5.0
LIMITES = httpx.Limits(max_connections=20, max_keepalive_connections=10)
# [UNVERIFIED] Codes d'erreur de Supabase Auth pour une session ou un utilisateur disparus.
CODES_SESSION_REVOQUEE = frozenset(
    {"session_not_found", "user_not_found", "bad_jwt", "session_expired"}
)
_CODE_VALIDE = re.compile(r"[a-z0-9_]{1,64}")


def _code_erreur(reponse: httpx.Response) -> str:
    """`error_code` du corps JSON, ou « inconnu » (corps illisible, absent ou de forme inattendue)."""
    try:
        code = reponse.json().get("error_code")
    except Exception:
        return "inconnu"
    return code if isinstance(code, str) and _CODE_VALIDE.fullmatch(code) else "inconnu"


class SupabaseSessionAuth:
    """Client httpx partagé (connexions réutilisées) : à fermer avec `fermer()` à l'arrêt."""

    def __init__(
        self,
        supabase_url: str,
        cle_service: str,
        delai: float = DELAI_SECONDES,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = f"{supabase_url.rstrip('/')}/auth/v1/user"
        self._cle = cle_service
        self._delai = delai
        self._http = httpx.AsyncClient(timeout=delai, limits=LIMITES, transport=transport)

    async def fermer(self) -> None:
        await self._http.aclose()

    async def verifier(self, jeton: str) -> EtatSession:
        # La clé de service n'est envoyée que comme `apikey` (exigée par l'API Auth) ;
        # c'est le jeton de la personne qui identifie la session.
        en_tetes = {"Authorization": f"Bearer {jeton}", "apikey": self._cle}
        try:
            # Délai global en plus des délais par phase de httpx.
            reponse = await asyncio.wait_for(
                self._http.get(self._url, headers=en_tetes), timeout=self._delai
            )
        except Exception as exc:  # échec fermé ; CancelledError n'est pas interceptée
            journal.warning("Supabase Auth injoignable : %s", type(exc).__name__)
            return EtatSession.INDISPONIBLE
        statut = reponse.status_code
        if statut == 200:
            return EtatSession.VALIDE
        if statut in (401, 403):
            code = _code_erreur(reponse)
            if code in CODES_SESSION_REVOQUEE:
                return EtatSession.REVOQUEE
            journal.error(
                "Refus inattendu de Supabase Auth (clé ou configuration ?) : statut %s, code %s",
                statut,
                code,
            )
            return EtatSession.INDISPONIBLE
        journal.warning("Réponse inattendue de Supabase Auth : statut %s", statut)
        return EtatSession.INDISPONIBLE
