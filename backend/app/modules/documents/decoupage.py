r"""Découpage du texte d'une page en passages, par jetons.

Comptage de jetons : APPROXIMATION déterministe, hors ligne, identique pour la taille et le recouvrement.
Un jeton est un mot (`\w+`) ou un signe de ponctuation isolé ; les espaces ne comptent pas. Ce n'est pas le
tokeniseur du modèle d'embeddings (un mot français coûte souvent 1 à 3 jetons de modèle) : la taille réelle
en jetons du modèle est à vérifier avec les vraies clés (`deferred-work.md`). Aucun téléchargement à
l'exécution, aucune dépendance.

Le découpage ne traite qu'UNE page à la fois : un passage ne traverse donc jamais une frontière de page.
Le texte d'un passage est un extrait exact de la page (espaces internes conservés).
"""

import re

_JETON = re.compile(r"\w+|[^\w\s]")


def compter_jetons(texte: str) -> int:
    return sum(1 for _ in _JETON.finditer(texte))


_INTERDITS = re.compile("[\x00\ud800-\udfff]")
LONGUEUR_MAX_PAR_DEFAUT = 6000


def assainir(texte: str) -> str:
    """Retire les NUL et les substituts Unicode isolés (refusés par Postgres et par l'encodage UTF-8)."""
    return _INTERDITS.sub("", texte)


def _borner(passage: str, max_caracteres: int) -> list[str]:
    """Scinde un passage plus long que `max_caracteres` (jeton géant : texte dense sans espaces)."""
    return [passage[i : i + max_caracteres] for i in range(0, len(passage), max_caracteres)]


def decouper(
    texte: str, taille: int, recouvrement: int, max_caracteres: int = LONGUEUR_MAX_PAR_DEFAUT
) -> list[str]:
    """Passages de `taille` jetons au plus, chacun reprenant les `recouvrement` derniers du précédent."""
    if taille < 1 or not 0 <= recouvrement < taille or max_caracteres < 1:
        raise ValueError("taille, recouvrement et longueur maximale invalides")
    bornes = [m.span() for m in _JETON.finditer(texte)]
    if not bornes:
        return []
    pas = taille - recouvrement
    passages: list[str] = []
    debut = 0
    while True:
        fin = min(debut + taille, len(bornes))
        # Longueur en caractères bornée : un passage de 500 « jetons » peut en compter des milliers.
        passages += _borner(texte[bornes[debut][0] : bornes[fin - 1][1]], max_caracteres)
        if fin == len(bornes):
            return passages
        debut += pas
