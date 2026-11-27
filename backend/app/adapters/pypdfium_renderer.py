"""Adaptateur pypdfium2 + Pillow du port `PageRenderer` : une page de PDF -> image WebP, sans accès réseau.

Une seule page est rendue en mémoire à la fois (bitmap puis image Pillow libérés avant la page suivante) pour
tenir sous 512 Mo. Le rendu est à l'échelle du « grand côté » demandé (1 400 px par défaut) : la taille de
l'image ne dépend jamais de la taille déclarée de la page. Aucun message d'erreur ne reprend de contenu du PDF.
"""

import io
import logging
import threading

import pypdfium2 as pdfium
from pypdfium2 import PdfiumError

from app.ports.page_renderer import ErreurRendu

journal = logging.getLogger("app.rendu")

TYPE_MIME = "image/webp"
ECHELLE_MAX = 20.0  # garde-fou : page de dimensions presque nulles


class _RenduPdfium:
    def __init__(self, document: pdfium.PdfDocument, grand_cote_px: int, qualite_webp: int) -> None:
        self._document = document
        self._grand_cote = grand_cote_px
        self._qualite = qualite_webp
        # pdfium n'est pas thread-safe : `fermer()` attend la fin d'un rendu en cours dans un autre fil.
        self._verrou = threading.Lock()

    def rendre_page(self, numero: int) -> bytes:
        if numero < 1:
            raise ErreurRendu("Numéro de page invalide")
        with self._verrou:
            return self._rendre(numero)

    def _rendre(self, numero: int) -> bytes:
        try:
            page = self._document[numero - 1]
            try:
                largeur, hauteur = page.get_size()  # points (1/72 pouce)
                echelle = min(self._grand_cote / max(largeur, hauteur, 1.0), ECHELLE_MAX)
                bitmap = page.render(scale=echelle)
                try:
                    image = bitmap.to_pil().convert("RGB")
                finally:
                    bitmap.close()
            finally:
                page.close()
            try:
                sortie = io.BytesIO()
                image.save(sortie, format="WEBP", quality=self._qualite)
            finally:
                image.close()
            return sortie.getvalue()
        except ErreurRendu:
            raise
        except (PdfiumError, IndexError, ValueError, OSError, MemoryError) as exc:
            journal.warning("Rendu de page impossible : %s", type(exc).__name__)
            raise ErreurRendu("Page impossible à rendre") from None

    def fermer(self) -> None:
        try:
            with self._verrou:
                self._document.close()
        except Exception as exc:  # une fermeture ratée ne doit jamais faire échouer l'indexation
            journal.warning("Fermeture du document impossible : %s", type(exc).__name__)


class PypdfiumRenderer:
    def __init__(self, grand_cote_px: int = 1400, qualite_webp: int = 80) -> None:
        self._grand_cote = grand_cote_px
        self._qualite = qualite_webp

    def ouvrir(self, contenu: bytes) -> _RenduPdfium:
        try:
            document = pdfium.PdfDocument(contenu)
        except (PdfiumError, ValueError, OSError) as exc:
            journal.warning("Ouverture du document pour le rendu impossible : %s", type(exc).__name__)
            raise ErreurRendu("Document illisible") from None
        return _RenduPdfium(document, self._grand_cote, self._qualite)
