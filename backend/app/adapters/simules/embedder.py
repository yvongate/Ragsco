"""Faux du port `Embedder` pour les tests : vecteurs déterministes, pannes et points d'arrêt injectables."""

import hashlib
from collections.abc import Awaitable, Callable

from app.ports.embedder import EmbedderIndisponible

DIMENSION = 1536


def vecteur_de(texte: str, dimension: int = DIMENSION) -> list[float]:
    """Vecteur déterministe non nul dérivé du texte (aucun appel réseau)."""
    empreinte = hashlib.sha256(texte.encode()).digest()
    return [(empreinte[i % len(empreinte)] + 1) / 256 for i in range(dimension)]


class FauxEmbedder:
    """`appels` garde le texte de chaque lot. `echec` : exception levée à chaque appel (ou à partir de
    l'appel numéro `echec_des`, en comptant depuis 1). `avant_appel` : coroutine appelée au début de chaque
    appel (point d'arrêt pour simuler une longue vectorisation ou un événement concurrent)."""

    def __init__(self, dimension: int = DIMENSION) -> None:
        self._dimension = dimension
        self.appels: list[list[str]] = []
        self.echec: Exception | None = None
        self.echec_des = 1
        self.avant_appel: Callable[[], Awaitable[None]] | None = None

    @property
    def modele(self) -> str:
        return "modele-de-test"

    @property
    def dimension(self) -> int:
        return self._dimension

    async def vectoriser(self, textes: list[str]) -> list[list[float]]:
        self.appels.append(list(textes))
        if self.avant_appel is not None:
            await self.avant_appel()
        if self.echec is not None and len(self.appels) >= self.echec_des:
            raise self.echec
        return [vecteur_de(texte, self._dimension) for texte in textes]


def panne_fournisseur() -> Exception:
    return EmbedderIndisponible("fournisseur indisponible")
