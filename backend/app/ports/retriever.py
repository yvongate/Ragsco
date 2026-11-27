"""Port `Retriever` : recherche des passages des cours pertinents pour une question (AD-31).

Les services n'appellent jamais pgvector directement : adaptateur réel dans `app/adapters/pgvector/`, faux dans
les tests. Le port porte le FILTRE DE CONTRAT : seuls les passages interrogeables sont renvoyés (Document `actif`,
indexation `termine`, passage de la tentative courante, hors quarantaine, modèle d'embedding courant). Aucun
texte de question ni de passage dans les messages d'erreur ou les journaux.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol


class ErreurRetriever(Exception):
    """Échec de la recherche."""


class RechercheIndisponible(ErreurRetriever):
    """Base de données injoignable, en erreur ou en délai dépassé."""


@dataclass(frozen=True)
class PassageTrouve:
    """Un passage renvoyé par la fusion RRF ; `rang` vaut 1 pour le plus pertinent.

    `similarites` : similarité cosinus de ce passage avec les AUTRES passages renvoyés par la même recherche (clé :
    `passage_id` de l'autre passage), calculée en base (jamais de vecteur transféré) ; vide si le calcul a échoué ou
    pour un adaptateur qui ne la fournit pas. Hors comparaison et hors hachage : deux passages égaux le restent.

    `similarite_question` : similarité cosinus de ce passage avec la question (`1 - distance`, déjà calculée par la
    recherche vectorielle) ; `None` pour un passage venu du seul plein texte ou pour un adaptateur qui ne la fournit pas.
    Tracée pour une calibration future (couverture par le cours), jamais utilisée comme seuil. Hors comparaison."""

    passage_id: uuid.UUID
    document_id: uuid.UUID
    nom_document: str
    matiere_id: uuid.UUID
    matiere: str
    page: int
    section: str | None
    modalite: str  # `texte` | `visuel`
    texte: str
    rang: int
    similarites: Mapping[uuid.UUID, float] = field(default_factory=dict, compare=False, hash=False, repr=False)
    similarite_question: float | None = field(default=None, compare=False, hash=False, repr=False)


class Retriever(Protocol):
    async def rechercher(self, texte: str, embedding: list[float], limite: int = 20) -> list[PassageTrouve]:
        """Recherche vectorielle (cosinus) et plein texte française, fusionnées par RRF ; au plus `limite` passages
        (20 par défaut), du plus au moins pertinent. Lève `RechercheIndisponible` en cas de panne."""
        ...

    async def compter_documents(self) -> int:
        """Nombre de Documents interrogeables (même filtre de contrat, au moins un passage retenu)."""
        ...
