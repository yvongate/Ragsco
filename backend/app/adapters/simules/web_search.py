"""Faux du port `WebSearch` pour les tests : résultats fixes, panne, délai et points d'observation injectables."""

import asyncio

from app.ports.web_search import ResultatWeb, WebSearchIndisponible


def resultat(numero: int, **champs) -> ResultatWeb:
    valeurs = {
        "titre": f"Article {numero} sur le routage",
        "url": f"https://exemple{numero}.org/articles/{numero}",
        "domaine": f"exemple{numero}.org",
        "extrait": f"Le routage décrit dans l'article {numero} choisit le meilleur chemin.",
    }
    valeurs.update(champs)
    return ResultatWeb(**valeurs)


class FauxWebSearch:
    """`resultats` : renvoyés tels quels (tronqués à `nombre`). `panne` : exception levée à l'appel. `delai` : attente en
    secondes avant de répondre (3600 = blocage). `appels` garde `(requete, nombre)`."""

    def __init__(self, resultats: list[ResultatWeb] | None = None, panne: Exception | None = None) -> None:
        self.resultats = [resultat(i) for i in range(1, 4)] if resultats is None else resultats
        self.panne = panne
        self.delai = 0.0
        self.appels: list[tuple[str, int]] = []

    async def rechercher(self, requete: str, nombre: int = 5) -> list[ResultatWeb]:
        self.appels.append((requete, nombre))
        if self.delai:
            await asyncio.sleep(self.delai)
        if self.panne is not None:
            raise self.panne
        return list(self.resultats)[:nombre]


def panne_web() -> Exception:
    return WebSearchIndisponible("service de recherche indisponible")
