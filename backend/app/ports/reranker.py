"""Port `Reranker` : notation de la pertinence des passages pour une question (story 3.7, AR-4).

Les services n'appellent jamais le modèle directement : adaptateur sur le petit modèle dans `app/adapters/`, faux dans les
tests. Le port ne décide rien (ni sélection, ni choix cours / mixte / web : `chat.pipeline.decider`) : il note.
"""

from collections.abc import Sequence
from typing import Protocol

from app.ports.retriever import PassageTrouve


class RerankerIndisponible(Exception):
    """Le petit modèle est indisponible (après le nouvel essai) : la question reste conservée (panne côté flux)."""


class RerankerQuotaEpuise(RerankerIndisponible):
    """Crédit du fournisseur du petit modèle épuisé (`LLMQuotaEpuise`, sans nouvel essai) : code `IA_CREDIT_EPUISE`."""


class Reranker(Protocol):
    async def noter(self, question: str, passages: Sequence[PassageTrouve]) -> list[int]:
        """Note de 0 à 3 de chaque passage (même ordre, même longueur que `passages`), en UN appel au petit modèle.

        Jamais d'échec ouvert : une note hors de 0..3, un indice inconnu ou dupliqué, un passage manquant compte pour 0 ;
        une sortie entièrement non conforme donne 0 à tous les passages. Lève `RerankerIndisponible` seulement si le
        petit modèle est indisponible (délai, panne, quota, refus) après le nouvel essai. Ni la question ni le texte
        d'un passage ne figurent dans un message d'erreur ou un journal."""
        ...
