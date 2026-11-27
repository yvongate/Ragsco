"""Outils statistiques et de normalisation des métriques d'évaluation (stories 7.5 et 7.6) : proportions, intervalle de Wilson, texte.

Tout est déterministe et sans réseau. Une proportion est toujours un dictionnaire `n`, `d`, `taux`, `ic95_bas`, `ic95_haut`,
`non_significatif` : le rapport lisible n'affiche jamais un pourcentage sans son numérateur et son dénominateur (`formater`).
"""

import math
import re
import unicodedata

Z_95 = 1.96
SEUIL_SIGNIFICATIF = 5  # un sous-groupe de moins de 5 questions est marqué « non significatif »


def wilson(n: int, d: int, z: float = Z_95) -> tuple[float, float] | None:
    """Intervalle de confiance de Wilson (par défaut 95 %) de la proportion n / d ; `None` si d = 0 (aucune observation)."""
    if d <= 0:
        return None
    p = n / d
    z2 = z * z
    denominateur = 1 + z2 / d
    centre = (p + z2 / (2 * d)) / denominateur
    marge = z * math.sqrt(p * (1 - p) / d + z2 / (4 * d * d)) / denominateur
    return max(0.0, centre - marge), min(1.0, centre + marge)


def proportion(n: int, d: int, seuil: int = SEUIL_SIGNIFICATIF) -> dict:
    """Proportion n / d avec intervalle de Wilson ; d = 0 : taux et intervalle nuls (jamais de division par zéro)."""
    intervalle = wilson(n, d)
    return {
        "n": n,
        "d": d,
        "taux": round(n / d, 4) if d else None,
        "ic95_bas": None if intervalle is None else round(intervalle[0], 4),
        "ic95_haut": None if intervalle is None else round(intervalle[1], 4),
        "non_significatif": 0 < d < seuil,
    }


def moyenne(valeurs: list[float]) -> dict:
    """Moyenne simple (par exemple le MRR) avec son effectif ; aucune valeur : `valeur` nulle."""
    return {"valeur": round(sum(valeurs) / len(valeurs), 4) if valeurs else None, "d": len(valeurs)}


def pourcent(taux: float | None) -> str:
    return "n/d" if taux is None else f"{taux * 100:.1f}".replace(".", ",") + " %"


def formater(p: dict, unite: str = "question") -> str:
    """`31 / 38 (81,6 %)` ; `0 / 0 (aucune question)` ; avec la mention « non significatif » sous 5 observations."""
    if p["d"] == 0:
        return f"0 / 0 (aucune {unite})"
    texte = f"{p['n']} / {p['d']} ({pourcent(p['taux'])})"
    if p["non_significatif"]:
        texte += f" non significatif (moins de {SEUIL_SIGNIFICATIF} {unite}s)"
    return texte


def formater_moyenne(m: dict) -> str:
    return "n/d (aucune question)" if m["valeur"] is None else f"{m['valeur']:.3f}".replace(".", ",") + f" sur {m['d']} question(s)"


def normaliser(texte: str) -> str:
    """Minuscules, sans accents, espaces réduits : pour comparer un nom de document ou un mot-clé."""
    decompose = unicodedata.normalize("NFKD", texte or "")
    sans_accents = "".join(c for c in decompose if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", sans_accents.casefold()).strip()
