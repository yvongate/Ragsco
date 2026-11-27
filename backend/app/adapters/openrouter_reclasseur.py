"""Adaptateur du port `Reclasseur` : route `POST {url_base}/rerank` d'OpenRouter, par httpx.

Corps `{"model", "query", "documents", "top_n"}`, tout statut 2xx accepté, délai propre un peu plus court que celui du pipeline
(`max(0.5, délai - 0.5)`), clé dans l'en-tête `Authorization` seulement. Réponse attendue (vérifiée par
une sonde réelle le 2026-11-24) : `{"results": [{"index": int, "relevance_score": float, "document": {...}}], "usage": {...}}`.
Validation stricte : liste non vide, chaque `index` entier dans la plage et sans doublon, chaque `relevance_score` numérique
fini, au moins `min(top_n, nombre de documents)` résultats ; sinon `ReclasseurIndisponible`. Indices renvoyés par score
décroissant (ordre de la réponse à score égal). AUCUN nouvel essai (le délai de la question compte plus), y compris sur 429.
Clé absente : `ReclasseurIndisponible` sans rien envoyer. Ni la clé, ni la question, ni les passages, ni le détail d'une
exception ne sont journalisés ou renvoyés : les messages d'erreur ne portent qu'un type d'erreur ou un statut HTTP. Un crédit
du fournisseur épuisé (`est_quota` : tout 402, ou 403/429 portant un code de quota) écrit en plus une ligne d'erreur explicite,
sans donnée.
"""

import asyncio
import logging
import math
from collections.abc import Sequence

import httpx

from app.adapters.openai_llm_client import est_quota
from app.ports.llm_client import JOURNAL_CREDIT_EPUISE
from app.ports.reclasseur import ReclasseurIndisponible

journal = logging.getLogger("app.chat")

DELAI_SECONDES = 6.0
LIMITES = httpx.Limits(max_connections=5, max_keepalive_connections=2)


def lire_classement(donnees: object, nombre_documents: int, garder: int) -> list[int]:
    """Indices des `min(garder, nombre_documents)` meilleurs documents ; lève `ValueError` si la réponse est incohérente."""
    if not isinstance(donnees, dict) or not isinstance(donnees.get("results"), list) or not donnees["results"]:
        raise ValueError("forme inattendue")
    vus: set[int] = set()
    notes: list[tuple[float, int]] = []
    for element in donnees["results"]:
        if not isinstance(element, dict):
            raise ValueError("résultat inattendu")
        indice = element.get("index")
        score = element.get("relevance_score")
        if isinstance(indice, bool) or not isinstance(indice, int) or not 0 <= indice < nombre_documents or indice in vus:
            raise ValueError("indice invalide")
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
            raise ValueError("score invalide")
        vus.add(indice)
        notes.append((float(score), indice))
    attendus = min(garder, nombre_documents)
    if len(notes) < attendus:
        raise ValueError("réponse incomplète")
    classes = sorted(range(len(notes)), key=lambda k: -notes[k][0])  # tri stable : ordre de la réponse à score égal
    return [notes[k][1] for k in classes[:attendus]]


class OpenRouterReclasseur:
    """Client httpx partagé : à fermer avec `fermer()` à l'arrêt."""

    def __init__(
        self,
        cle_api: str | None,
        modele: str,
        url_base: str = "https://openrouter.ai/api/v1",
        delai: float = DELAI_SECONDES,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._cle = cle_api
        self.modele = modele  # public : repris dans l'empreinte de configuration de l'évaluation
        self._url = f"{url_base.rstrip('/')}/rerank"
        # Un peu plus court que le plafond du pipeline (même réglage) : `ReclasseurIndisponible` part avant le délai extérieur.
        self._delai = max(0.5, delai - 0.5)
        self._http = httpx.AsyncClient(timeout=self._delai, limits=LIMITES, transport=transport)

    async def fermer(self) -> None:
        await self._http.aclose()

    async def reclasser(self, question: str, textes: Sequence[str], garder: int) -> list[int]:
        if not self._cle:
            raise ReclasseurIndisponible("Clé absente")
        textes = list(textes)
        if not textes:
            return []
        garder = max(1, garder)
        corps = {"model": self.modele, "query": question, "documents": textes, "top_n": min(garder, len(textes))}
        try:
            reponse = await asyncio.wait_for(
                self._http.post(self._url, json=corps, headers={"Authorization": f"Bearer {self._cle}"}),
                timeout=self._delai,
            )
        except Exception as exc:  # délai, réseau ; CancelledError n'est pas interceptée ; le détail peut citer la requête
            raise ReclasseurIndisponible(type(exc).__name__) from None
        if not reponse.is_success:
            if est_quota(reponse):  # crédit épuisé (tout 402, ou 403/429 portant un code de quota) : signal de l'Administrateur ; le pipeline continue sans reclassement
                journal.error(JOURNAL_CREDIT_EPUISE, "reclassement", reponse.status_code)
            raise ReclasseurIndisponible(f"statut {reponse.status_code}")
        try:
            return lire_classement(reponse.json(), len(textes), garder)
        except Exception:
            raise ReclasseurIndisponible("Réponse illisible") from None
