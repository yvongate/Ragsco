"""Faux du port `Reranker` pour les tests : notes fixes (ou calculées), panne et blocage injectables."""

import asyncio
from collections.abc import Callable, Sequence

from app.ports.reranker import RerankerIndisponible
from app.ports.retriever import PassageTrouve


class FauxReranker:
    """`notes` : une note par passage, dans l'ordre fourni (complétée par 0 si trop courte) ; `calcul` : fonction
    `(question, passages) -> notes` prioritaire ; `panne` : levée à l'appel ; `delai` : attente (3600 = blocage).
    `appels` garde `(question, passages)`."""

    def __init__(self, notes: Sequence[object] | None = None, panne: Exception | None = None) -> None:
        self.notes = list(notes) if notes is not None else None
        self.calcul: Callable[[str, Sequence[PassageTrouve]], list] | None = None
        self.panne = panne
        self.delai = 0.0
        self.appels: list[tuple[str, list[PassageTrouve]]] = []

    async def noter(self, question: str, passages: Sequence[PassageTrouve]) -> list:
        self.appels.append((question, list(passages)))
        if self.delai:
            await asyncio.sleep(self.delai)
        if self.panne is not None:
            raise self.panne
        if self.calcul is not None:
            return self.calcul(question, passages)
        if self.notes is None:
            return [3] * len(passages)
        return (self.notes + [0] * len(passages))[: len(passages)]


def panne_notation() -> Exception:
    return RerankerIndisponible("petit modèle indisponible")
