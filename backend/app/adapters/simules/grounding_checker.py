"""Simulateur du port `GroundingChecker` : verdict fixe ou calculé, panne et blocage injectables."""

import asyncio
from collections.abc import Callable, Sequence

from app.ports.grounding_checker import ExtraitCite, FondementIndisponible, VerdictFondement


class FauxGroundingChecker:
    """`soutenue` : verdict par défaut (vrai) ; `marqueurs_non_soutenus` : rendus quand `soutenue` est faux ; `calcul` :
    `(reponse, extraits) -> VerdictFondement`, prioritaire ; `panne` : levée à l'appel ; `delai` : attente (3600 = blocage).
    `appels` garde `(reponse, extraits)`, `questions_recues` la question de chaque appel."""

    def __init__(self, soutenue: bool = True, marqueurs_non_soutenus: tuple[int, ...] = (), panne: Exception | None = None) -> None:
        self.soutenue = soutenue
        self.marqueurs_non_soutenus = marqueurs_non_soutenus
        self.panne = panne
        self.delai = 0.0
        self.calcul: Callable[[str, Sequence[ExtraitCite]], VerdictFondement] | None = None
        self.appels: list[tuple[str, list[ExtraitCite]]] = []
        self.images_recues: list[tuple[int, ...]] = []  # vision au moment de la réponse : numéros des images par appel
        self.questions_recues: list[str] = []

    async def verifier(
        self, reponse: str, extraits: Sequence[ExtraitCite], images: Sequence = (), question: str = ""
    ) -> VerdictFondement:
        self.appels.append((reponse, list(extraits)))
        self.questions_recues.append(question)
        self.images_recues.append(tuple(i.ordre for i in images))
        if self.delai:
            await asyncio.sleep(self.delai)
        if self.panne is not None:
            raise self.panne
        if self.calcul is not None:
            return self.calcul(reponse, extraits)
        return VerdictFondement(self.soutenue, () if self.soutenue else self.marqueurs_non_soutenus)


def panne_fondement() -> Exception:
    return FondementIndisponible("contrôle du fondement indisponible")
