"""Adaptateur pypdf du port `DocumentParser` : texte natif page par page, sans accès réseau.

pypdf ne télécharge rien. Tout XML éventuel (métadonnées XMP) passe par `defusedxml` : `defuse_stdlib()`
est appelé avant l'import de pypdf pour que les analyseurs XML de la bibliothèque standard refusent
entités externes et expansions abusives. Aucun message d'erreur ne reprend de texte du document.
"""

import logging
from io import BytesIO

import defusedxml

defusedxml.defuse_stdlib()

from pypdf import PdfReader  # noqa: E402  (après defuse_stdlib, volontairement)

from app.ports.document_parser import FichierIllisible  # noqa: E402

# pypdf signale en avertissement ce qu'il répare lui-même : bruit sans intérêt (et sans contenu utile).
logging.getLogger("pypdf").setLevel(logging.ERROR)


class _PdfOuvert:
    def __init__(self, lecteur: PdfReader, nombre_pages: int) -> None:
        self._lecteur = lecteur
        self._nombre_pages = nombre_pages

    @property
    def nombre_pages(self) -> int:
        return self._nombre_pages

    def texte_page(self, numero: int) -> str:
        if not 1 <= numero <= self._nombre_pages:
            raise ValueError("numéro de page hors limites")
        try:
            return self._lecteur.pages[numero - 1].extract_text() or ""
        except Exception:
            raise FichierIllisible("Page illisible") from None


class PypdfParser:
    def ouvrir(self, contenu: bytes) -> _PdfOuvert:
        try:
            lecteur = PdfReader(BytesIO(contenu))
            if lecteur.is_encrypted and not lecteur.decrypt(""):
                # Protégé par un mot de passe que nous n'avons pas.
                raise FichierIllisible("Document protégé par mot de passe")
            return _PdfOuvert(lecteur, len(lecteur.pages))
        except FichierIllisible:
            raise
        except Exception:
            raise FichierIllisible("Document corrompu ou illisible") from None
