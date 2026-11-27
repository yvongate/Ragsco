"""Faux du port `PageRenderer` pour les tests : images d'octets reconnaissables, pannes injectables."""

import threading
from collections.abc import Callable

from app.ports.page_renderer import ErreurRendu


class _RenduOuvertFaux:
    def __init__(self, parent: "FauxPageRenderer") -> None:
        self._parent = parent

    def rendre_page(self, numero: int) -> bytes:
        parent = self._parent
        parent.rendus.append(numero)
        parent.en_cours += 1
        try:
            if parent.bloquer is not None:
                parent.bloquer.wait()  # rendu long dans un fil, jusqu'à `set()`
            if parent.page_impossible == numero:
                raise ErreurRendu("page impossible à rendre")
            if parent.apres_rendu is not None:
                parent.apres_rendu()
            # En-tête WebP factice + numéro de page ; `remplissage` fixe la taille pour tester le cumul.
            return b"RIFF\x00\x00\x00\x00WEBPfaux-page-%d" % numero + b"\x00" * parent.remplissage
        finally:
            parent.en_cours -= 1

    def fermer(self) -> None:
        if self._parent.en_cours:
            self._parent.fermee_pendant_rendu = True  # fermeture d'un document encore utilisé par un fil
        self._parent.fermetures += 1


class FauxPageRenderer:
    """`page_impossible` : numéro de page dont le rendu échoue ; `illisible` : l'ouverture échoue ;
    `remplissage` : octets ajoutés à chaque image ; `rendus` : pages rendues, dans l'ordre."""

    def __init__(self) -> None:
        self.illisible = False
        self.page_impossible: int | None = None
        self.remplissage = 0
        self.rendus: list[int] = []
        self.ouvertures = 0
        self.fermetures = 0
        self.en_cours = 0  # rendus en cours dans un fil
        self.fermee_pendant_rendu = False
        self.bloquer: threading.Event | None = None
        self.apres_rendu: Callable[[], None] | None = None  # appelé dans le fil, une fois la page rendue

    def ouvrir(self, contenu: bytes) -> _RenduOuvertFaux:
        self.ouvertures += 1
        if self.illisible:
            raise ErreurRendu("document illisible")
        return _RenduOuvertFaux(self)
