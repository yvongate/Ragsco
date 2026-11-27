"""Faux du port `DocumentParser` pour les tests : pages en mémoire, pannes injectables."""

import threading

from app.ports.document_parser import FichierIllisible


class _DocumentOuvertFaux:
    def __init__(self, parent: "FauxDocumentParser") -> None:
        self._parent = parent

    @property
    def nombre_pages(self) -> int:
        return len(self._parent.pages)

    def texte_page(self, numero: int) -> str:
        if self._parent.page_illisible == numero:
            raise FichierIllisible("page illisible")
        return self._parent.pages[numero - 1]


class FauxDocumentParser:
    """`pages` : texte de chaque page (chaîne vide = page sans texte), quel que soit le contenu reçu.
    `illisible` : l'ouverture échoue ; `page_illisible` : numéro de page dont la lecture échoue."""

    def __init__(self, pages: list[str] | None = None) -> None:
        self.pages = pages or []
        self.illisible = False
        self.page_illisible: int | None = None
        self.ouvertures = 0
        self.bloquer: threading.Event | None = None

    def ouvrir(self, contenu: bytes) -> _DocumentOuvertFaux:
        self.ouvertures += 1
        if self.bloquer is not None:
            self.bloquer.wait()  # appel bloquant qui ne rend pas la main (dans un fil) jusqu'à `set()`
        if self.illisible:
            raise FichierIllisible("document illisible")
        return _DocumentOuvertFaux(self)
