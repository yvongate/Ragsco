"""Faux du port `FileStorage` pour les tests : mémoire, pannes et points d'arrêt injectables."""

from collections.abc import Awaitable, Callable
from typing import BinaryIO

from app.ports.file_storage import ErreurStockage, ObjetIntrouvable, StockageIndisponible


class FauxFileStorage:
    """Objets en mémoire (`objets`). `echec_depot` / `echec_suppression` : exception à lever.

    `avant_depot` : coroutine appelée au début de chaque dépôt (barrière pour forcer l'entrelacement
    de deux requêtes). `depots` et `suppressions` gardent l'historique des appels.
    """

    def __init__(self) -> None:
        self.objets: dict[str, bytes] = {}
        self.depots: list[str] = []
        self.suppressions: list[str] = []
        self.echec_depot: Exception | None = None
        self.echec_suppression: Exception | None = None
        self.echec_lecture: Exception | None = None
        self.pannes_lecture = 0  # nombre de lectures qui échouent (indisponibilité) avant de réussir
        self.lectures: list[str] = []
        self.echec_liste: Exception | None = None
        self.avant_depot: Callable[[str], Awaitable[None]] | None = None

    async def deposer(
        self, chemin: str, contenu: BinaryIO, taille: int, type_mime: str, ecraser: bool = False
    ) -> None:
        self.depots.append(chemin)
        if self.avant_depot is not None:
            await self.avant_depot(chemin)
        if self.echec_depot is not None:
            raise self.echec_depot
        donnees = contenu.read()
        assert len(donnees) == taille, "taille annoncée différente du contenu lu"
        if chemin in self.objets and not ecraser:
            raise ErreurStockage("objet existant")
        self.objets[chemin] = donnees

    async def telecharger(self, chemin: str, taille_max: int) -> bytes:
        self.lectures.append(chemin)
        if self.pannes_lecture > 0:
            self.pannes_lecture -= 1
            raise StockageIndisponible("panne passagère")
        if self.echec_lecture is not None:
            raise self.echec_lecture
        if chemin not in self.objets:
            raise ObjetIntrouvable("objet absent")
        donnees = self.objets[chemin]
        if len(donnees) > taille_max:
            raise ErreurStockage("objet trop gros")
        return donnees

    async def lister(self, prefixe: str) -> list[str]:
        if self.echec_liste is not None:
            raise self.echec_liste
        prefixe = prefixe.rstrip("/") + "/"
        return sorted(c for c in self.objets if c.startswith(prefixe) and "/" not in c[len(prefixe) :])

    async def supprimer(self, chemin: str) -> None:
        self.suppressions.append(chemin)
        if self.echec_suppression is not None:
            raise self.echec_suppression
        self.objets.pop(chemin, None)


def panne_delai() -> Exception:
    return StockageIndisponible("délai dépassé")
