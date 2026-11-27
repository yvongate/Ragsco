"""Adaptateur OpenAI du port `Embedder` (API REST d'embeddings par httpx).

`POST {url_base}/embeddings` avec `{"model", "input", "dimensions", "encoding_format"}`. Délai de 10 s par
appel, un seul nouvel essai (erreur réseau, délai, 429 ou 5xx), puis `EmbedderIndisponible`. Crédit épuisé (tout `402`, ou
`403`/`429` portant un code de quota) : `EmbedderQuotaEpuise` sans nouvel essai, avec une ligne d'erreur explicite. Le nom du
modèle, la dimension et l'URL de base viennent de la configuration. La clé n'est envoyée que dans l'en-tête
`Authorization` : ni la clé, ni les textes, ni le détail d'une exception ne sont journalisés ni renvoyés.
Clé absente : chaque appel lève `EmbedderIndisponible` (le Document passe en échec, rien n'est appelé).
"""

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable

import httpx

from app.adapters.openai_llm_client import est_quota
from app.ports.embedder import EmbedderIndisponible, EmbedderQuotaEpuise
from app.ports.llm_client import JOURNAL_CREDIT_EPUISE

journal = logging.getLogger("app.embeddings")

DELAI_SECONDES = 10.0
ESSAIS = 2  # un appel + un seul nouvel essai
LIMITES = httpx.Limits(max_connections=5, max_keepalive_connections=2)
STATUTS_REESSAYABLES = frozenset({408, 409, 429, 500, 502, 503, 504})
ATTENTE_MAX_SECONDES = 2.0  # plafond de l'attente `Retry-After` avant le second essai


class OpenAIEmbedder:
    """Client httpx partagé : à fermer avec `fermer()` à l'arrêt."""

    def __init__(
        self,
        cle_api: str | None,
        modele: str,
        dimension: int,
        url_base: str = "https://api.openai.com/v1",
        delai: float = DELAI_SECONDES,
        transport: httpx.AsyncBaseTransport | None = None,
        attente: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._attente = attente  # injectable : les tests n'attendent pas réellement
        self._cle = cle_api
        self._modele = modele
        self._dimension = dimension
        self._url = f"{url_base.rstrip('/')}/embeddings"
        self._delai = delai
        self._http = httpx.AsyncClient(timeout=delai, limits=LIMITES, transport=transport)

    @property
    def modele(self) -> str:
        return self._modele

    @property
    def dimension(self) -> int:
        return self._dimension

    async def fermer(self) -> None:
        await self._http.aclose()

    async def vectoriser(self, textes: list[str]) -> list[list[float]]:
        if not textes:
            return []
        if not self._cle:
            journal.error("Clé d'API d'embeddings absente : vectorisation impossible")
            raise EmbedderIndisponible("Clé d'API absente")
        for essai in range(1, ESSAIS + 1):
            try:
                return await self._appeler(textes)
            except _ErreurTransitoire as exc:
                journal.warning("Embeddings en échec (essai %s sur %s) : %s", essai, ESSAIS, exc)
                if essai == ESSAIS:
                    raise EmbedderIndisponible("Fournisseur d'embeddings indisponible") from None
                if exc.attente > 0:
                    await self._attente(min(exc.attente, ATTENTE_MAX_SECONDES))
        raise AssertionError("inatteignable")  # pragma: no cover

    async def _appeler(self, textes: list[str]) -> list[list[float]]:
        corps = {
            "model": self._modele,
            "input": textes,
            "dimensions": self._dimension,
            "encoding_format": "float",
        }
        try:
            reponse = await asyncio.wait_for(
                self._http.post(
                    self._url, json=corps, headers={"Authorization": f"Bearer {self._cle}"}
                ),
                timeout=self._delai,
            )
        except Exception as exc:  # délai, réseau ; CancelledError n'est pas interceptée
            raise _ErreurTransitoire(type(exc).__name__) from None
        if est_quota(reponse):  # tout 402, ou 403/429 portant un code de quota : crédit épuisé, inutile de réessayer
            journal.error(JOURNAL_CREDIT_EPUISE, "embeddings", reponse.status_code)
            raise EmbedderQuotaEpuise("Quota du fournisseur d'embeddings épuisé")
        if reponse.status_code in STATUTS_REESSAYABLES:
            raise _ErreurTransitoire(
                f"statut {reponse.status_code}", _lire_retry_after(reponse.headers.get("retry-after"))
            )
        if reponse.status_code != 200:
            # Refus définitif (clé invalide, requête refusée) : inutile de réessayer.
            journal.error("Embeddings refusés : statut %s", reponse.status_code)
            raise EmbedderIndisponible(f"Requête refusée (statut {reponse.status_code})")
        return self._lire(reponse, len(textes))

    def _lire(self, reponse: httpx.Response, attendu: int) -> list[list[float]]:
        try:
            donnees = reponse.json()["data"]
            indices = [element["index"] for element in donnees]
            if any(type(i) is not int for i in indices):
                raise ValueError
            ordonnees = sorted(donnees, key=lambda element: element["index"])
            vecteurs = [[float(x) for x in element["embedding"]] for element in ordonnees]
        except Exception:
            raise EmbedderIndisponible("Réponse d'embeddings illisible") from None
        # Les index doivent former exactement 0..n-1, sans doublon ni trou.
        if sorted(indices) != list(range(attendu)):
            raise EmbedderIndisponible("Index de la réponse d'embeddings inattendus")
        if any(len(v) != self._dimension for v in vecteurs):
            raise EmbedderIndisponible("Réponse d'embeddings de forme inattendue")
        if not all(math.isfinite(x) for v in vecteurs for x in v):
            raise EmbedderIndisponible("Vecteur invalide (NaN ou infini) dans la réponse d'embeddings")
        return vecteurs


def _lire_retry_after(valeur: str | None) -> float:
    """Secondes annoncées par `Retry-After` ; 0 si absent ou si ce n'est pas un nombre de secondes."""
    try:
        secondes = float(valeur) if valeur is not None else 0.0
    except ValueError:
        return 0.0
    return secondes if math.isfinite(secondes) and secondes > 0 else 0.0


class _ErreurTransitoire(Exception):
    """Erreur qui justifie le nouvel essai ; le texte ne contient que type d'erreur ou statut."""

    def __init__(self, message: str, attente: float = 0.0) -> None:
        super().__init__(message)
        self.attente = attente
