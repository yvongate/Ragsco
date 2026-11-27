"""Fusion RRF (Reciprocal Rank Fusion) de listes ordonnées d'identifiants, sans accès base."""

from collections.abc import Hashable, Sequence


def fusionner_rrf[T: Hashable](listes: Sequence[Sequence[T]], constante: int, limite: int) -> list[T]:
    """Score d'un élément = somme sur les listes où il figure de `1 / (constante + rang)` (rang à partir de 1) ;
    un élément présent dans deux listes n'apparaît qu'une fois. Tri par score décroissant ; à score égal,
    l'élément au meilleur rang (le plus petit, toutes listes confondues) puis l'ordre d'apparition
    (déterministe). Au plus `limite`."""
    scores: dict[T, float] = {}
    meilleur_rang: dict[T, int] = {}
    apparition: dict[T, int] = {}
    for liste in listes:
        for rang, element in enumerate(liste, start=1):
            scores[element] = scores.get(element, 0.0) + 1.0 / (constante + rang)
            meilleur_rang[element] = min(meilleur_rang.get(element, rang), rang)
            apparition.setdefault(element, len(apparition))
    ordonnes = sorted(scores, key=lambda e: (-scores[e], meilleur_rang[e], apparition[e]))
    return ordonnes[:limite]
