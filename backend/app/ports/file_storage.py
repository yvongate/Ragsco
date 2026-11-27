"""Port `FileStorage` : dépôt, lecture et suppression de fichiers dans un stockage privé.

Les services n'appellent jamais Supabase Storage directement : ils passent par ce port
(adaptateur réel dans `app/adapters/`, faux dans les tests). Les chemins sont relatifs au bucket
(par exemple `documents/<document_id>/1`).
"""

from typing import BinaryIO, Protocol


class ErreurStockage(Exception):
    """Échec du stockage (erreur du service, réseau, refus). Le message ne contient aucune donnée sensible."""


class ObjetIntrouvable(ErreurStockage):
    """L'objet demandé n'existe pas."""


class StockageIndisponible(ErreurStockage):
    """Délai dépassé ou service injoignable."""


class FileStorage(Protocol):
    async def deposer(
        self, chemin: str, contenu: BinaryIO, taille: int, type_mime: str, ecraser: bool = False
    ) -> None:
        """Dépose `contenu` (lu depuis sa position courante, `taille` octets) sous `chemin`.

        Refuse d'écraser un objet existant, sauf si `ecraser` est vrai (images de pages d'une nouvelle
        tentative d'indexation). Lève `ErreurStockage` en cas d'échec.
        """
        ...

    async def telecharger(self, chemin: str, taille_max: int) -> bytes:
        """Contenu de l'objet déposé sous `chemin`, au plus `taille_max` octets.

        Lève `ErreurStockage` si l'objet est absent, plus gros que `taille_max` ou illisible.
        """
        ...

    async def lister(self, prefixe: str) -> list[str]:
        """Chemins complets des objets situés directement sous `prefixe` (par exemple `documents/<id>/pages`).

        Toutes les pages de résultats sont lues (pas de limite à 1 000 objets). Liste vide si rien n'existe. Lève `ErreurStockage` en cas d'échec.
        """
        ...

    async def supprimer(self, chemin: str) -> None:
        """Supprime l'objet ; l'absence de l'objet n'est pas une erreur. Lève `ErreurStockage` sinon."""
        ...
