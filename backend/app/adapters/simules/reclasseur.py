"""Faux du port `Reclasseur` pour les tests : ordre imposé (ou calculé), panne et blocage injectables, appels enregistrés."""

import asyncio
from collections.abc import Callable, Sequence

from app.ports.reclasseur import ReclasseurIndisponible


class FauxReclasseur:
    """`ordre` : indices renvoyés tels quels (tronqués à `garder`) ; absent : ordre inverse de l'entrée (le dernier en tête).
    `calcul` : fonction `(question, textes, garder) -> indices` prioritaire ; `panne` : levée à l'appel ; `delai` : attente
    (3600 = blocage). `appels` garde `(question, textes, garder)`."""

    def __init__(self, ordre: Sequence[object] | None = None, panne: Exception | None = None) -> None:
        self.ordre = list(ordre) if ordre is not None else None
        self.calcul: Callable[[str, Sequence[str], int], list] | None = None
        self.panne = panne
        self.delai = 0.0
        self.appels: list[tuple[str, list[str], int]] = []

    async def reclasser(self, question: str, textes: Sequence[str], garder: int) -> list:
        self.appels.append((question, list(textes), garder))
        if self.delai:
            await asyncio.sleep(self.delai)
        if self.panne is not None:
            raise self.panne
        if self.calcul is not None:
            return self.calcul(question, textes, garder)
        if self.ordre is None:
            return list(reversed(range(len(textes))))[:garder]
        return self.ordre[:garder]


def panne_reclassement() -> Exception:
    return ReclasseurIndisponible("reclasseur indisponible")
