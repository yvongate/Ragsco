"""Seuils de l'évaluation (story 7.9) : chargement strict de `evals/seuils.yaml` et évaluation des seuils absolus et relatifs.

Aucun appel réseau ni modèle ; les valeurs sont des NOMBRES (jamais de texte de question ou de réponse).
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

FICHIER_SEUILS = Path(__file__).resolve().parent / "seuils.yaml"
STATUTS = ("a_valider", "valide")
OPERATEURS = (">=", "<=")
SENS = ("baisse", "hausse")


class SeuilsInvalides(ValueError):
    pass


@dataclass(frozen=True)
class SeuilAbsolu:
    nom: str
    metrique: str
    operateur: str
    valeur: float
    exigence: str


@dataclass(frozen=True)
class SeuilRelatif:
    metrique: str
    sens: str
    marge_points: float | None = None
    marge_questions: int | None = None
    marge_relative: float | None = None


@dataclass(frozen=True)
class Seuils:
    statut: str
    absolus: tuple[SeuilAbsolu, ...]
    relatifs: tuple[SeuilRelatif, ...]


def _nombre(valeur: Any, contexte: str) -> float:
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)) or valeur < 0:
        raise SeuilsInvalides(f"seuils.yaml : {contexte} doit être un nombre positif ou nul")
    return valeur


def charger_seuils(chemin: Path | str = FICHIER_SEUILS, metriques: set[str] | None = None) -> Seuils:
    """Lit `seuils.yaml` ; fichier absent, YAML invalide, métrique inconnue ou valeur non numérique : `SeuilsInvalides` (jamais de repli silencieux)."""
    chemin = Path(chemin)
    if not chemin.exists():
        raise SeuilsInvalides(f"seuils.yaml introuvable : {chemin.name}")
    try:
        brut = yaml.safe_load(chemin.read_text(encoding="utf-8")) or {}
    except (yaml.YAMLError, OSError) as exc:
        raise SeuilsInvalides(f"seuils.yaml illisible ({type(exc).__name__})") from None
    if not isinstance(brut, dict) or not isinstance(brut.get("absolus"), dict) or not isinstance(brut.get("relatifs"), dict):
        raise SeuilsInvalides("seuils.yaml : sections `absolus` et `relatifs` attendues")
    statut = brut.get("statut")
    if statut not in STATUTS:
        raise SeuilsInvalides(f"seuils.yaml : `statut` doit valoir {' ou '.join(STATUTS)}")
    absolus, relatifs = [], []
    for nom, s in brut["absolus"].items():
        if not isinstance(s, dict) or s.get("operateur") not in OPERATEURS or not isinstance(s.get("metrique"), str):
            raise SeuilsInvalides(f"seuils.yaml : seuil absolu `{nom}` invalide (metrique, operateur {'/'.join(OPERATEURS)}, valeur)")
        if metriques is not None and s["metrique"] not in metriques:
            raise SeuilsInvalides(f"seuils.yaml : seuil absolu `{nom}` : métrique inconnue `{s['metrique']}`")
        absolus.append(SeuilAbsolu(nom, s["metrique"], s["operateur"], _nombre(s.get("valeur"), f"`{nom}.valeur`"), str(s.get("exigence", ""))))
    for metrique, s in brut["relatifs"].items():
        if not isinstance(s, dict) or s.get("sens") not in SENS:
            raise SeuilsInvalides(f"seuils.yaml : seuil relatif `{metrique}` invalide (sens {'/'.join(SENS)})")
        if metriques is not None and metrique not in metriques:
            raise SeuilsInvalides(f"seuils.yaml : seuil relatif : métrique inconnue `{metrique}`")
        points, questions, relative = s.get("marge_points"), s.get("marge_questions"), s.get("marge_relative")
        if relative is None and points is None and questions is None:
            raise SeuilsInvalides(f"seuils.yaml : seuil relatif `{metrique}` sans marge")
        relatifs.append(
            SeuilRelatif(
                metrique, s["sens"],
                None if points is None else _nombre(points, f"`{metrique}.marge_points`"),
                None if questions is None else int(_nombre(questions, f"`{metrique}.marge_questions`")),
                None if relative is None else _nombre(relative, f"`{metrique}.marge_relative`"),
            )  # fmt: skip
        )
    return Seuils(statut, tuple(absolus), tuple(relatifs))


def evaluer_absolus(metriques: dict[str, dict], seuils: Seuils) -> list[dict]:
    """Un résultat par seuil absolu : `conforme`, `echec` ou `non_mesure` (valeur nulle : section absente ou dénominateur nul)."""
    resultats = []
    for s in seuils.absolus:
        valeur = (metriques.get(s.metrique) or {}).get("valeur")
        if valeur is None:
            statut = "non_mesure"
        else:
            statut = "conforme" if (valeur >= s.valeur if s.operateur == ">=" else valeur <= s.valeur) else "echec"
        resultats.append({"seuil": s.nom, "metrique": s.metrique, "operateur": s.operateur, "attendu": s.valeur, "valeur": valeur, "statut": statut, "exigence": s.exigence})
    return resultats


def marge_taux(seuil: SeuilRelatif, denominateur: int | None) -> float:
    """Plus grande de la marge en points et de la marge en questions rapportée au dénominateur courant."""
    candidates = [seuil.marge_points or 0.0]
    if seuil.marge_questions and denominateur:
        candidates.append(seuil.marge_questions / denominateur)
    return max(candidates)


def evaluer_relatifs(courantes: dict[str, dict], reference: dict[str, dict], seuils: Seuils) -> list[dict]:
    """Un résultat par seuil relatif : `ok`, `alerte` ou `non_comparable` (métrique absente d'un côté)."""
    resultats = []
    for s in seuils.relatifs:
        c, r = courantes.get(s.metrique) or {}, reference.get(s.metrique) or {}
        vc, vr = c.get("valeur"), r.get("valeur")
        ligne = {"metrique": s.metrique, "sens": s.sens, "reference": vr, "courante": vc, "ecart": None, "marge": None, "statut": "non_comparable"}
        if vc is not None and vr is not None:
            if s.marge_relative is not None:
                marge = s.marge_relative * abs(vr)
                ecart = vc - vr
                ligne["marge_relative"] = s.marge_relative
            else:
                marge, ecart = marge_taux(s, c.get("d")), vc - vr
            pire = ecart > marge if s.sens == "hausse" else -ecart > marge
            ligne.update(ecart=round(ecart, 6), marge=round(marge, 6), statut="alerte" if pire else "ok")
        resultats.append(ligne)
    return resultats
