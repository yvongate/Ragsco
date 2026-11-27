"""Port `DocumentParser` : extraction du texte natif d'un document, page par page.

L'adaptateur réel (`app/adapters/pypdf_parser.py`) n'accède jamais au réseau. Les erreurs sont typées :
le service n'a pas à connaître la bibliothèque sous-jacente. Les messages d'erreur ne contiennent jamais
de texte du document.
"""

from typing import Protocol


class ErreurParseur(Exception):
    """Échec d'extraction."""


class FichierIllisible(ErreurParseur):
    """Fichier corrompu, protégé par mot de passe ou dans un format non reconnu."""


class DocumentOuvert(Protocol):
    """Document ouvert en mémoire. Appels bloquants (à lancer hors de la boucle d'événements)."""

    @property
    def nombre_pages(self) -> int: ...

    def texte_page(self, numero: int) -> str:
        """Texte natif de la page `numero` (de 1 à `nombre_pages`) ; chaîne vide si elle n'en a pas.

        Lève `FichierIllisible` si la page est illisible.
        """
        ...


class DocumentParser(Protocol):
    def ouvrir(self, contenu: bytes) -> DocumentOuvert:
        """Ouvre le document ; lève `FichierIllisible` s'il est corrompu ou protégé par mot de passe."""
        ...
