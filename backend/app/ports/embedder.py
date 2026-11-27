"""Port `Embedder` : vectorisation de textes par un modèle d'embeddings.

Les services n'appellent jamais le fournisseur directement : adaptateur réel dans `app/adapters/`, faux
dans les tests. Le nom du modèle ne vient que de la configuration. Les messages d'erreur ne contiennent
ni texte envoyé, ni clé d'API.
"""

from typing import Protocol


class ErreurEmbedder(Exception):
    """Échec de vectorisation."""


class EmbedderIndisponible(ErreurEmbedder):
    """Fournisseur injoignable, en erreur, en délai dépassé, clé absente ou réponse invalide."""


class EmbedderQuotaEpuise(EmbedderIndisponible):
    """Crédit, quota ou facturation du fournisseur d'embeddings épuisé (tout 402, ou 403/429 portant un code de quota) : aucun
    nouvel essai, code `IA_CREDIT_EPUISE`."""


class Embedder(Protocol):
    @property
    def modele(self) -> str:
        """Nom du modèle (enregistré avec chaque passage)."""
        ...

    @property
    def dimension(self) -> int:
        """Nombre de dimensions des vecteurs renvoyés."""
        ...

    async def vectoriser(self, textes: list[str]) -> list[list[float]]:
        """Un vecteur par texte, dans l'ordre. Délai de 10 s par appel, un seul nouvel essai.

        Lève `EmbedderIndisponible` après le nouvel essai.
        """
        ...
