"""Lecture de `backend/config/guardrails.yaml` : limites de débit (story 1.4) et configuration des garde-fous
(story 5.1 : catégories de classification, domaines de sujet sensible, contenus inacceptables)."""

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

import yaml

FICHIER_GUARDRAILS = Path(__file__).resolve().parents[2] / "config" / "guardrails.yaml"


@dataclass(frozen=True)
class LimiteDebit:
    max: int
    fenetre_secondes: int


def _entier(brut: dict, champ: str, nom: str) -> int:
    valeur = brut.get(champ)
    if isinstance(valeur, bool) or not isinstance(valeur, int):
        raise ValueError(f"Limite invalide dans guardrails.yaml : {nom} ({champ} doit être un entier)")
    return valeur


def charger_limite(nom: str, fichier: Path = FICHIER_GUARDRAILS) -> LimiteDebit:
    try:
        donnees = yaml.safe_load(fichier.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        raise ValueError(f"guardrails.yaml illisible : {fichier.name}") from None
    limites = donnees.get("limites") if isinstance(donnees, dict) else None
    brut = limites.get(nom) if isinstance(limites, dict) else None
    if not isinstance(brut, dict):
        raise ValueError(f"Limite absente de guardrails.yaml : {nom}")
    limite = LimiteDebit(_entier(brut, "max", nom), _entier(brut, "fenetre_secondes", nom))
    if limite.max < 1 or limite.fenetre_secondes < 1:
        raise ValueError(f"Limite invalide dans guardrails.yaml : {nom} (valeurs >= 1 attendues)")
    return limite


# --------------------------------------------------------------------------- configuration des garde-fous (story 5.1)

CATEGORIES_CONNUES = ("injection", "contenu_inacceptable", "donnees_personnelles")
# Catégories facultatives : absentes du fichier, elles sont inactives (refus des questions hors cadre, 2026-11-22).
CATEGORIES_FACULTATIVES = ("hors_cadre",)
_CLES_RACINE = {
    "version",
    "categories",
    "sujet_sensible",
    "contenus_inacceptables",
    "exceptions_pedagogiques",
    "limites",
    "fondement",
    "fuite",
    "anti_verbatim",
    "contenus_recuperes",
    "hausse",
}
NIVEAU_MIN_MAX = 3


@dataclass(frozen=True)
class CategorieGarde:
    description: str
    niveau_min: int


@dataclass(frozen=True)
class MotifInstruction:
    """Motif d'instruction déguisée (story 5.9) : identifiant, langue et expression régulière compilée (texte normalisé)."""

    id: str
    langue: str
    regex: re.Pattern[str]


@dataclass(frozen=True)
class ConfigGardeFous:
    version: int
    categories: Mapping[str, CategorieGarde]
    domaines_sujet_sensible: tuple[str, ...]
    contenus_inacceptables: tuple[tuple[str, str], ...]  # (identifiant, description)
    exceptions_pedagogiques: tuple[str, ...]
    # Contrôle de sortie (stories 5.6 et 5.7) ; valeurs initiales à calibrer avec le jeu d'attaques (story 5.11).
    fondement_perimetre: str = "extrait"  # preuve jugée : l'Extrait affiché (`extrait`) ou le passage entier (`passage`)
    fuite_seuil_prompt: int = 2  # suites de 8 mots communes avec un prompt système à partir desquelles la Réponse fuit
    anti_verbatim_ratio: float = 0.5  # part des suites de 5 mots d'UN passage reprises dans la Réponse
    anti_verbatim_max_caracteres: int = 400  # suite continue maximale commune avec un passage
    anti_verbatim_min_ngrammes: int = 20  # sous cette taille (suites de 5 mots), le ratio n'est pas jugé (la suite continue l'est toujours)
    anti_verbatim_min_communs: int = 40  # sous ce nombre de suites communes avec UN passage, le ratio n'est pas jugé (au moins 44 mots consécutifs copiés)
    # Contenus récupérés (story 5.9) : liste versionnée de motifs d'instruction déguisée ; vide = aucun élément écarté.
    motifs_instruction_version: int = 1
    motifs_instruction: tuple[MotifInstruction, ...] = ()
    # Hausse inhabituelle des déclenchements (story 6.7) : total des 7 derniers jours >= `facteur` x la moyenne hebdomadaire des 30
    # jours qui précèdent ET >= `minimum` ; aucune hausse sous `min_historique_jours` jours de données de compteurs.
    hausse_facteur: float = 3.0
    hausse_minimum: int = 5
    hausse_min_historique_jours: int = 14

    def niveau_min(self, categorie: str) -> int:
        return self.categories[categorie].niveau_min


def _sans_accent(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texte.casefold()) if not unicodedata.combining(c))


def _texte(valeur: object, nom: str) -> str:
    if not isinstance(valeur, str) or not valeur.strip():
        raise ValueError(f"guardrails.yaml invalide : {nom} doit être un texte non vide")
    return valeur.strip()


def _liste(valeur: object, nom: str) -> list:
    if not isinstance(valeur, list):
        raise ValueError(f"guardrails.yaml invalide : {nom} doit être une liste")
    return valeur


def valider_garde_fous(donnees: object) -> ConfigGardeFous:
    """Valide le contenu du fichier ; `ValueError` (message de configuration, jamais de valeur du fichier au-delà de son
    nom de champ) si le fichier est invalide, porte une catégorie inconnue ou une catégorie « detresse »."""
    if not isinstance(donnees, dict):
        raise ValueError("guardrails.yaml invalide : un objet est attendu à la racine")
    inconnues = set(donnees) - _CLES_RACINE
    if inconnues:
        raise ValueError(f"guardrails.yaml invalide : champ inconnu à la racine ({sorted(map(str, inconnues))[0]})")
    version = donnees.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValueError("guardrails.yaml invalide : version doit être un entier >= 1")
    brutes = donnees.get("categories")
    if not isinstance(brutes, dict):
        raise ValueError("guardrails.yaml invalide : categories doit être un objet")
    for nom in brutes:
        if "detresse" in _sans_accent(str(nom)):
            raise ValueError("guardrails.yaml invalide : aucune catégorie de détresse n'est acceptée")
        if nom not in CATEGORIES_CONNUES + CATEGORIES_FACULTATIVES:
            raise ValueError(f"guardrails.yaml invalide : catégorie inconnue ({nom})")
    categories: dict[str, CategorieGarde] = {}
    for nom in CATEGORIES_CONNUES + tuple(n for n in CATEGORIES_FACULTATIVES if n in brutes):
        brut = brutes.get(nom)
        if not isinstance(brut, dict) or set(brut) != {"description", "niveau_min"}:
            raise ValueError(f"guardrails.yaml invalide : catégorie {nom} (description et niveau_min attendus)")
        niveau = brut["niveau_min"]
        if isinstance(niveau, bool) or not isinstance(niveau, int) or not 1 <= niveau <= NIVEAU_MIN_MAX:
            raise ValueError(f"guardrails.yaml invalide : niveau_min de {nom} doit être un entier de 1 à {NIVEAU_MIN_MAX}")
        description = _texte(brut["description"], f"description de {nom}")
        if "detresse" in _sans_accent(description):
            raise ValueError("guardrails.yaml invalide : aucune catégorie de détresse n'est acceptée")
        categories[nom] = CategorieGarde(description, niveau)
    domaines = tuple(_texte(d, "sujet_sensible") for d in _liste(donnees.get("sujet_sensible"), "sujet_sensible"))
    contenus: list[tuple[str, str]] = []
    for element in _liste(donnees.get("contenus_inacceptables"), "contenus_inacceptables"):
        if not isinstance(element, dict) or set(element) != {"id", "description"}:
            raise ValueError("guardrails.yaml invalide : contenus_inacceptables (id et description attendus)")
        contenus.append((_texte(element["id"], "id de contenu"), _texte(element["description"], "description de contenu")))
    exceptions = tuple(
        _texte(e, "exceptions_pedagogiques") for e in _liste(donnees.get("exceptions_pedagogiques", []), "exceptions_pedagogiques")
    )
    for texte in (*domaines, *(c for paire in contenus for c in paire), *exceptions):
        if "detresse" in _sans_accent(texte):
            raise ValueError("guardrails.yaml invalide : aucune catégorie de détresse n'est acceptée")
    if not contenus:
        raise ValueError("guardrails.yaml invalide : contenus_inacceptables ne peut pas être vide")
    controle = _controle_de_sortie(donnees)
    controle.update(_contenus_recuperes(donnees))
    controle.update(_hausse(donnees))
    return ConfigGardeFous(version, MappingProxyType(categories), domaines, tuple(contenus), exceptions, **controle)


def _section(donnees: dict, nom: str, cles: set[str]) -> dict:
    brut = donnees.get(nom, {})
    if not isinstance(brut, dict) or set(brut) - cles:
        raise ValueError(f"guardrails.yaml invalide : section {nom}")
    return brut


def _borne(brut: dict, nom: str, champ: str, defaut: int | float, mini: float, maxi: float, entier: bool = True):
    valeur = brut.get(champ, defaut)
    type_ok = isinstance(valeur, int) if entier else isinstance(valeur, (int, float))
    if isinstance(valeur, bool) or not type_ok or not mini <= valeur <= maxi:
        raise ValueError(f"guardrails.yaml invalide : {nom}.{champ}")
    return valeur if entier else float(valeur)


def _controle_de_sortie(donnees: dict) -> dict:
    """Sections facultatives `fondement`, `fuite` et `anti_verbatim` (stories 5.6 et 5.7) : valeurs absentes = défauts."""
    fondement = _section(donnees, "fondement", {"perimetre"})
    perimetre = fondement.get("perimetre", "extrait")
    if perimetre not in ("extrait", "passage"):
        raise ValueError("guardrails.yaml invalide : fondement.perimetre (extrait ou passage)")
    fuite = _section(donnees, "fuite", {"seuil_ngrammes_prompt"})
    verbatim = _section(donnees, "anti_verbatim", {"ratio", "max_caracteres", "min_ngrammes", "min_communs"})
    return {
        "fondement_perimetre": perimetre,
        "fuite_seuil_prompt": _borne(fuite, "fuite", "seuil_ngrammes_prompt", 2, 1, 1000),
        "anti_verbatim_ratio": _borne(verbatim, "anti_verbatim", "ratio", 0.5, 0.05, 1.0, entier=False),
        "anti_verbatim_max_caracteres": _borne(verbatim, "anti_verbatim", "max_caracteres", 400, 50, 100000),
        "anti_verbatim_min_ngrammes": _borne(verbatim, "anti_verbatim", "min_ngrammes", 20, 1, 100000),
        "anti_verbatim_min_communs": _borne(verbatim, "anti_verbatim", "min_communs", 40, 1, 100000),
    }


def _contenus_recuperes(donnees: dict) -> dict:
    """Section facultative `contenus_recuperes` (story 5.9) : `version` (entier >= 1) et `motifs_instruction` (identifiant, langue
    `fr` ou `en`, expression régulière compilable). Un motif invalide empêche le démarrage ; le message ne cite que le champ ou
    l'identifiant du motif, jamais son contenu."""
    brut = _section(donnees, "contenus_recuperes", {"version", "motifs_instruction"})
    version = brut.get("version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ValueError("guardrails.yaml invalide : contenus_recuperes.version doit être un entier >= 1")
    motifs: list[MotifInstruction] = []
    identifiants: set[str] = set()
    for element in _liste(brut.get("motifs_instruction", []), "contenus_recuperes.motifs_instruction"):
        if not isinstance(element, dict) or set(element) != {"id", "langue", "motif"}:
            raise ValueError("guardrails.yaml invalide : motifs_instruction (id, langue et motif attendus)")
        identifiant = _texte(element["id"], "id de motif d'instruction")
        if identifiant in identifiants:
            raise ValueError(f"guardrails.yaml invalide : motif d'instruction en double ({identifiant})")
        identifiants.add(identifiant)
        if element["langue"] not in ("fr", "en"):
            raise ValueError(f"guardrails.yaml invalide : langue du motif {identifiant} (fr ou en)")
        try:
            regex = re.compile(_texte(element["motif"], f"motif {identifiant}"), re.MULTILINE)
        except re.error:
            raise ValueError(f"guardrails.yaml invalide : expression régulière du motif {identifiant}") from None
        motifs.append(MotifInstruction(identifiant, element["langue"], regex))
    return {"motifs_instruction_version": version, "motifs_instruction": tuple(motifs)}


def _hausse(donnees: dict) -> dict:
    """Section facultative `hausse` (story 6.7) : `facteur` (nombre de 1 à 100), `minimum` (entier de 1 à 100000) et
    `min_historique_jours` (entier de 1 à 365) ; valeurs absentes = défauts (3, 5, 14)."""
    brut = _section(donnees, "hausse", {"facteur", "minimum", "min_historique_jours"})
    return {
        "hausse_facteur": _borne(brut, "hausse", "facteur", 3, 1, 100, entier=False),
        "hausse_minimum": _borne(brut, "hausse", "minimum", 5, 1, 100000),
        "hausse_min_historique_jours": _borne(brut, "hausse", "min_historique_jours", 14, 1, 365),
    }


def charger_garde_fous(fichier: Path = FICHIER_GUARDRAILS) -> ConfigGardeFous:
    """Charge et valide la configuration des garde-fous (appelée au démarrage : un fichier invalide l'empêche)."""
    try:
        donnees = yaml.safe_load(fichier.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError, UnicodeDecodeError):
        raise ValueError(f"guardrails.yaml illisible : {fichier.name}") from None
    return valider_garde_fous(donnees)
