"""Configuration de l'évaluation (`evals/evals.yaml`) : seuils de doublons et de couverture du jeu, plafond de coût (M5, story 7.4)."""

from dataclasses import dataclass
from pathlib import Path

import yaml

FICHIER_CONFIGURATION = Path(__file__).resolve().parent / "evals.yaml"


class ConfigurationInvalide(ValueError):
    pass


@dataclass(frozen=True)
class ConfigurationEvals:
    seuil_doublons: float = 0.75
    mixte_min: int = 1
    besoin_visuel_min: int = 6
    partiel_min: int = 6
    hors_cours_min: int = 5
    plafond_usd: float | None = None
    temperature: float | None = 0.0  # story 7.3 : température des appels réels (zéro : reproductibilité) ; nul : valeur du fournisseur
    tolerance_pages: int = 0  # story 7.5 : tolérance de pages d'un « bon passage » (0 : page exacte)
    modele_juge: str | None = None  # story 7.7 : nom du modèle juge ; nul : `MODELE_JUGE` de l'environnement (mode réel), pas de juge en mode simulé
    seuil_fidelite: float = 0.8  # story 7.7 : une réponse dont la fidélité (part d'affirmations soutenues) est sous ce seuil est listée
    accord_min: float = 0.85  # story 7.7 : accord brut juge-humain sous lequel le juge est « non calibré »
    sm3_min: float = 0.90  # story 7.7 : SM-3 humaine sous laquelle le feu vert est refusé (7.12)
    graine_relecture: int = 20261115  # story 7.7 : graine du tirage de l'échantillon de relecture (inscrite dans le fichier)


def _section(brut: dict, nom: str) -> dict:
    valeur = brut.get(nom) or {}
    if not isinstance(valeur, dict):
        raise ConfigurationInvalide(f"evals.yaml : la section `{nom}` doit être un dictionnaire")
    return valeur


def _nombre(section: dict, cle: str, defaut, *, entier: bool = False, nul_permis: bool = False):
    valeur = section.get(cle, defaut)
    if valeur is None and nul_permis:
        return None
    est_nombre = isinstance(valeur, int) if entier else isinstance(valeur, (int, float))
    if isinstance(valeur, bool) or not est_nombre:
        raise ConfigurationInvalide(f"evals.yaml : `{cle}` doit être un nombre{' entier' if entier else ''}")
    return valeur


def charger_configuration(chemin: Path | str = FICHIER_CONFIGURATION) -> ConfigurationEvals:
    """Lit `evals.yaml` ; un fichier absent donne les valeurs par défaut, une valeur invalide lève `ConfigurationInvalide`."""
    chemin = Path(chemin)
    if not chemin.exists():
        return ConfigurationEvals()
    try:
        brut = yaml.safe_load(chemin.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ConfigurationInvalide(f"evals.yaml : YAML invalide ({exc})") from exc
    if not isinstance(brut, dict):
        raise ConfigurationInvalide("evals.yaml : un dictionnaire est attendu")
    doublons, couverture, evals = _section(brut, "doublons"), _section(brut, "couverture"), _section(brut, "evals")
    seuil = _nombre(doublons, "seuil_similarite", 0.75)
    if not 0 < seuil <= 1:
        raise ConfigurationInvalide("evals.yaml : `seuil_similarite` doit être compris entre 0 (exclu) et 1")
    plafond = _nombre(evals, "plafond_usd", None, nul_permis=True)
    if plafond is not None and plafond <= 0:
        raise ConfigurationInvalide("evals.yaml : `plafond_usd` doit être positif (ou nul : non renseigné)")
    temperature = _nombre(evals, "temperature", 0.0, nul_permis=True)
    if temperature is not None and not 0 <= temperature <= 2:
        raise ConfigurationInvalide("evals.yaml : `temperature` doit être comprise entre 0 et 2 (ou nulle)")
    metriques = _section(brut, "metriques")
    tolerance = _nombre(metriques, "tolerance_pages", 0, entier=True)
    if tolerance < 0:
        raise ConfigurationInvalide("evals.yaml : `tolerance_pages` ne peut pas être négative")
    juge = evals.get("modele_juge")
    if juge is not None and (not isinstance(juge, str) or not juge.strip()):
        raise ConfigurationInvalide("evals.yaml : `modele_juge` doit être un nom de modèle (ou nul)")
    fidelite, relecture = _section(brut, "fidelite"), _section(brut, "relecture")
    seuil_fidelite = _nombre(fidelite, "seuil_reponse", 0.8)
    accord_min, sm3_min = _nombre(relecture, "accord_min", 0.85), _nombre(relecture, "sm3_min", 0.90)
    if not all(0 < v <= 1 for v in (seuil_fidelite, accord_min, sm3_min)):
        raise ConfigurationInvalide("evals.yaml : `seuil_reponse`, `accord_min` et `sm3_min` doivent être compris entre 0 (exclu) et 1")
    graine = _nombre(relecture, "graine", 20261115, entier=True)
    minimums = {
        cle: _nombre(couverture, cle, defaut, entier=True)
        for cle, defaut in (("mixte_min", 1), ("besoin_visuel_min", 6), ("partiel_min", 6), ("hors_cours_min", 5))
    }
    if any(v < 0 for v in minimums.values()):
        raise ConfigurationInvalide("evals.yaml : les minimums de couverture ne peuvent pas être négatifs")
    return ConfigurationEvals(
        seuil_doublons=float(seuil),
        plafond_usd=None if plafond is None else float(plafond),
        temperature=None if temperature is None else float(temperature),
        modele_juge=juge.strip() if juge else None,
        seuil_fidelite=float(seuil_fidelite),
        accord_min=float(accord_min),
        sm3_min=float(sm3_min),
        graine_relecture=graine,
        tolerance_pages=tolerance,
        **minimums,
    )
