"""Faux du port `Retriever` pour les tests : passages fixes, pannes, délais et points d'observation injectables."""

import asyncio
import uuid
from collections.abc import Awaitable, Callable

from app.ports.retriever import PassageTrouve, RechercheIndisponible


def passage(numero: int, texte: str | None = None, **champs) -> PassageTrouve:
    valeurs = {
        "passage_id": uuid.UUID(int=numero),
        "document_id": uuid.UUID(int=1000 + numero),
        "nom_document": f"Cours de réseaux {numero}",
        "matiere_id": uuid.UUID(int=5000),
        "matiere": "Réseaux",
        "page": numero,
        "section": None,
        "modalite": "texte",
        "texte": texte or f"Texte du passage {numero} sur le routage.",
        "rang": numero,
    }
    valeurs.update(champs)
    return PassageTrouve(**valeurs)


class FauxRetriever:
    """`passages` : renvoyés tels quels par `rechercher` (tronqués à `limite`). `pannes` : exceptions levées aux
    premiers appels de `rechercher` (une par appel, dans l'ordre) ; `panne_comptage` : levée par `compter_documents`.
    `avant_recherche` : coroutine appelée au début de chaque recherche (blocage, événement concurrent)."""

    def __init__(self, passages: list[PassageTrouve] | None = None, nb_documents: int | None = None) -> None:
        self.passages = [passage(i) for i in range(1, 9)] if passages is None else passages
        self.nb_documents = nb_documents if nb_documents is not None else (1 if self.passages else 0)
        self.pannes: list[Exception] = []
        self.panne_comptage: Exception | None = None
        self.appels: list[tuple[str, list[float], int]] = []
        self.avant_recherche: Callable[[], Awaitable[None]] | None = None

    async def rechercher(self, texte: str, embedding: list[float], limite: int = 20) -> list[PassageTrouve]:
        self.appels.append((texte, embedding, limite))
        if self.avant_recherche is not None:
            await self.avant_recherche()
        if len(self.appels) <= len(self.pannes):
            raise self.pannes[len(self.appels) - 1]
        return self.passages[:limite]

    async def compter_documents(self) -> int:
        if self.panne_comptage is not None:
            raise self.panne_comptage
        return self.nb_documents


def panne_recherche() -> Exception:
    return RechercheIndisponible("recherche indisponible")


async def bloquer() -> None:
    await asyncio.sleep(3600)
