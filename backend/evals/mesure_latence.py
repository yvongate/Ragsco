"""Section « Latence » du rapport d'évaluation (story 7.11, NFR-2) : médiane et 95e centile par étape, depuis la trace de la story 7.3.

Aucun appel réseau ni modèle. Les valeurs viennent de `trace["etapes_duree_ms"]`, `premier_etape_ms`, `premier_jeton_ms` et `duree_totale_ms`
des exécutions ÉVALUÉES. La cible de NFR-2 (premier `jeton` en moins de 3 s, serveur éveillé) est AFFICHÉE avec son écart mais n'est jamais un
seuil bloquant : NFR-2 est d'abord mesuré ; si la médiane dépasse 3 s, c'est la définition de « premier contenu » du PRD qui est amendée
(par exemple premier signe de progression en moins de 3 s, premier contenu en moins de N s), pas le reranking qui est supprimé.
En mode simulé les durées sont celles des simulateurs : elles ne mesurent rien du réseau ni des modèles (indiqué dans la section).
"""

import math
import statistics

CIBLE_PREMIER_JETON_MS = 3000.0
# (clé, libellé, lecteur) : étapes demandées par l'AC. `classification` couvre classification ET réécriture (un seul appel du petit modèle).
ETAPES_LATENCE = (
    ("premier_signe", "Premier événement `etape` (premier signe de vie)", lambda t: t.get("premier_etape_ms")),
    ("classification_reecriture", "Classification et réécriture", lambda t: (t.get("etapes_duree_ms") or {}).get("classification")),
    ("embedding", "Vectorisation de la question", lambda t: (t.get("etapes_duree_ms") or {}).get("embedding")),
    ("recherche", "Recherche", lambda t: (t.get("etapes_duree_ms") or {}).get("recherche")),
    ("notation", "Notation des passages", lambda t: (t.get("etapes_duree_ms") or {}).get("notation")),
    ("premier_jeton", "Premier `jeton` (premier contenu, NFR-2)", lambda t: t.get("premier_jeton_ms")),
    ("generation", "Fin de génération", lambda t: (t.get("etapes_duree_ms") or {}).get("generation")),
    ("controle_sortie", "Contrôle de sortie", lambda t: (t.get("etapes_duree_ms") or {}).get("fondement")),
    ("total", "Total", lambda t: t.get("duree_totale_ms")),
)


def _exiger_finies(valeurs: list[float]) -> None:
    """Une durée NaN ou infinie fausserait silencieusement tous les centiles : refus explicite."""
    if any(v is None or not math.isfinite(float(v)) for v in valeurs):
        raise ValueError("durée non finie (NaN ou infinie) : mesure invalide")


def centile(valeurs: list[float], p: float) -> float | None:
    """Centile par rang le plus proche (`p` entre 0 et 100) ; liste vide : `None`."""
    if not valeurs:
        return None
    _exiger_finies(valeurs)
    triees = sorted(valeurs)
    rang = max(math.ceil(p / 100 * len(triees)), 1)
    return round(triees[min(rang, len(triees)) - 1], 2)


def resumer_durees(valeurs: list[float]) -> dict:
    """`n`, médiane, 95e centile et maximum (millisecondes) ; sans valeur, tout est `None` (jamais zéro)."""
    valeurs = [v for v in valeurs if v is not None]
    _exiger_finies(valeurs)
    valeurs = [float(v) for v in valeurs]
    if not valeurs:
        return {"n": 0, "mediane_ms": None, "p95_ms": None, "max_ms": None}
    return {"n": len(valeurs), "mediane_ms": round(statistics.median(valeurs), 2), "p95_ms": centile(valeurs, 95), "max_ms": round(max(valeurs), 2)}


def calculer_latence(entrees: list[dict], mode: str = "reel") -> dict:
    """`entrees` : exécutions du rapport (`statut_execution`, `trace`). Seules les exécutions évaluées comptent."""
    traces = [e["trace"] for e in entrees if e.get("statut_execution") == "evalue" and isinstance(e.get("trace"), dict)]
    etapes = {cle: {"libelle": libelle, **resumer_durees([lecteur(t) for t in traces if lecteur(t) is not None])} for cle, libelle, lecteur in ETAPES_LATENCE}
    mediane = etapes["premier_jeton"]["mediane_ms"]
    return {
        "version": 1,
        "mode": mode,
        "executions": len(traces),
        "indicatif": mode != "reel",  # simulé : durées des simulateurs, sans valeur pour NFR-2
        "etapes": etapes,
        "nfr2": {
            "cible_ms": CIBLE_PREMIER_JETON_MS,
            "mediane_premier_jeton_ms": mediane,
            "ecart_ms": None if mediane is None else round(mediane - CIBLE_PREMIER_JETON_MS, 2),
            "dans_la_cible": None if mediane is None else mediane <= CIBLE_PREMIER_JETON_MS,
            "bloquant": False,
        },
    }


def markdown_latence(latence: dict) -> list[str]:
    """Section « Latence » du `rapport.md` : nombres seulement."""
    lignes = ["## Latence", ""]
    if latence["indicatif"]:
        lignes += ["Mode simulé : durées des simulateurs, indicatives seulement (elles ne mesurent ni le réseau ni les modèles).", ""]
    lignes += [f"Exécutions évaluées : {latence['executions']}. Serveur éveillé (le rejeu n'inclut pas le réveil de Render).", ""]
    lignes += ["| Étape | N | Médiane (ms) | 95e centile (ms) | Maximum (ms) |", "| --- | --- | --- | --- | --- |"]
    for e in latence["etapes"].values():
        lignes.append(f"| {e['libelle']} | {e['n']} | {_v(e['mediane_ms'])} | {_v(e['p95_ms'])} | {_v(e['max_ms'])} |")
    n = latence["nfr2"]
    if n["mediane_premier_jeton_ms"] is None:
        lignes += ["", f"NFR-2 : premier `jeton` non mesuré (cible {n['cible_ms'] / 1000:g} s, non bloquante)."]
    else:
        verdict = "dans la cible" if n["dans_la_cible"] else "au-delà de la cible : amender la définition de « premier contenu » du PRD (premier signe de progression en moins de 3 s, premier contenu en moins de N s) plutôt que supprimer le reranking"
        lignes += ["", f"NFR-2 : médiane du premier `jeton` {n['mediane_premier_jeton_ms']} ms pour une cible de {n['cible_ms']:g} ms (écart {n['ecart_ms']:+g} ms) : {verdict}. Cible non bloquante."]
    return lignes


def _v(valeur) -> str:
    return "n/d" if valeur is None else f"{valeur:g}"
