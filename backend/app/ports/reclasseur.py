"""Port `Reclasseur` : reclassement croisé (*cross-encoder*) des passages trouvés, avant la notation par le petit modèle.

Distinct du port `Reranker` (notation 0 à 3 par le petit modèle, `app/ports/reranker.py`) : le reclasseur ne note pas, il
ORDONNE les passages par un score continu et n'en garde que les meilleurs. Indépendant du fournisseur : adaptateur réel dans
`app/adapters/openrouter_reclasseur.py`, faux dans `app/adapters/simules/reclasseur.py`. Facultatif et jamais bloquant :
le pipeline revient à l'ordre RRF, sans troncature, sur `ReclasseurIndisponible` ou une réponse incohérente.
"""

from collections.abc import Sequence
from typing import Protocol


class ReclasseurIndisponible(Exception):
    """Reclasseur indisponible (clé absente, panne, délai, limite de débit, réponse illisible ou incohérente).

    Le message ne contient jamais la question, un passage, la clé ni le détail d'une exception."""


class Reclasseur(Protocol):
    async def reclasser(self, question: str, textes: Sequence[str], garder: int) -> list[int]:
        """Indices (dans `textes`, à partir de 0) des `min(garder, len(textes))` meilleurs passages, du plus au moins pertinent.

        Les indices sont distincts et dans la plage. Lève `ReclasseurIndisponible` en cas de panne ou de réponse incohérente
        (aucun nouvel essai : le délai de la question compte plus)."""
        ...
