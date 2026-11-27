"""Adaptateur Supabase Auth Admin du port `AuthAdmin` (clé de service, jamais exposée).

[UNVERIFIED] La méthode exacte de révocation des sessions d'un AUTRE utilisateur par la clé de service n'a pas pu être vérifiée
(aucun réseau au développement) : l'adaptateur appelle `DELETE {SUPABASE_URL}/auth/v1/admin/users/{id}/sessions`. Toute réponse
hors 2xx (route absente comprise) lève `RevocationEchouee` : l'appelant la journalise et conserve la désactivation, `actif = false`
faisant foi à chaque requête (FR-15). Aucun bannissement. Le journal ne contient ni jeton, ni clé, ni URL, ni identifiant.

Story 8.1 : `supprimer_utilisateur` appelle `DELETE {SUPABASE_URL}/auth/v1/admin/users/{id}` (suppression définitive : l'API accepte
`should_soft_delete`, laissé à son défaut `false`). [UNVERIFIED] comme ci-dessus (aucun réseau au développement) : un `404` (utilisateur
déjà absent) est un succès (idempotence) ; toute autre réponse hors 2xx, un délai de 5 s dépassé ou une erreur réseau déclenchent UN
nouvel essai au plus (AD-39), puis l'exception est levée (`SuppressionEchouee` pour un statut). Rien n'est journalisé ici.
"""

import asyncio
import uuid

import httpx

DELAI_SECONDES = 5.0
LIMITES = httpx.Limits(max_connections=5, max_keepalive_connections=2)


class RevocationEchouee(Exception):
    """Réponse inattendue de Supabase Auth Admin (le statut HTTP est le seul détail porté)."""

    def __init__(self, statut: int) -> None:
        super().__init__(f"statut {statut}")
        self.statut = statut


class SuppressionEchouee(Exception):
    """Réponse inattendue de Supabase Auth Admin à la suppression d'un utilisateur (le statut HTTP est le seul détail porté)."""

    def __init__(self, statut: int) -> None:
        super().__init__(f"statut {statut}")
        self.statut = statut


class SupabaseAuthAdmin:
    """Client httpx partagé : à fermer avec `fermer()` à l'arrêt."""

    def __init__(
        self,
        supabase_url: str,
        cle_service: str,
        delai: float = DELAI_SECONDES,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base = f"{supabase_url.rstrip('/')}/auth/v1/admin/users"
        self._cle = cle_service
        self._delai = delai
        self._http = httpx.AsyncClient(timeout=delai, limits=LIMITES, transport=transport)

    async def fermer(self) -> None:
        await self._http.aclose()

    async def revoquer_sessions(self, user_id: uuid.UUID) -> None:
        en_tetes = {"Authorization": f"Bearer {self._cle}", "apikey": self._cle}
        reponse = await asyncio.wait_for(
            self._http.delete(f"{self._base}/{user_id}/sessions", headers=en_tetes), timeout=self._delai
        )
        if not 200 <= reponse.status_code < 300:
            raise RevocationEchouee(reponse.status_code)

    async def supprimer_utilisateur(self, user_id: uuid.UUID) -> None:
        """Suppression idempotente (404 = déjà absent = succès) ; délai de 5 s par essai, un nouvel essai au plus (AD-39)."""
        en_tetes = {"Authorization": f"Bearer {self._cle}", "apikey": self._cle}
        derniere: Exception | None = None
        for _ in range(2):
            try:
                reponse = await asyncio.wait_for(self._http.delete(f"{self._base}/{user_id}", headers=en_tetes), timeout=self._delai)
            except (asyncio.TimeoutError, httpx.HTTPError) as exc:  # CancelledError n'est pas interceptée
                derniere = exc
                continue
            if reponse.status_code == 404 or 200 <= reponse.status_code < 300:
                return
            derniere = SuppressionEchouee(reponse.status_code)
            if reponse.status_code < 500 and reponse.status_code != 429:
                break  # refus définitif (clé invalide, requête refusée) : un second essai ne changerait rien
        assert derniere is not None
        raise derniere
