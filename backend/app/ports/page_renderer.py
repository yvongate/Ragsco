"""Port `PageRenderer` : rendu d'une page de PDF en image WebP, une page en mémoire à la fois.

L'adaptateur réel (`app/adapters/pypdfium_renderer.py`) n'accède jamais au réseau. Les appels sont bloquants
(à lancer hors de la boucle d'événements). Les messages d'erreur ne contiennent jamais de texte du document.
"""

from typing import Protocol


class ErreurRendu(Exception):
    """Document ou page impossible à rendre."""


class RenduOuvert(Protocol):
    """Document ouvert pour le rendu ; `fermer()` libère la mémoire (à appeler en fin de pipeline)."""

    def rendre_page(self, numero: int) -> bytes:
        """Image WebP de la page `numero` (de 1 à `nombre_pages`), grand côté et qualité de la configuration.

        Lève `ErreurRendu` si la page est impossible à rendre.
        """
        ...

    def fermer(self) -> None: ...


class PageRenderer(Protocol):
    def ouvrir(self, contenu: bytes) -> RenduOuvert:
        """Ouvre le document ; lève `ErreurRendu` s'il est corrompu ou illisible."""
        ...
