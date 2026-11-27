"""Tarifs, estimation et coût réel de l'évaluation (story 7.4, NFR-T4). Aucun appel de modèle, aucune clé.

`tarifs.yaml` donne les USD par million de jetons d'entrée et de sortie PAR NOM DE MODÈLE (étape manuelle M5). Le coût réel est calculé
sur les `usage` relevés par la trace (7.3) ; l'embedding, dont le port ne rapporte pas l'usage, est estimé (4 caractères par jeton).
"""

from dataclasses import dataclass
from pathlib import Path

import yaml

FICHIER_TARIFS = Path(__file__).resolve().parent / "tarifs.yaml"
ROLES = ("principal", "petit", "embedding")
ESSAIS_MAX = 2  # un appel et un seul nouvel essai (AD-39)
# Reprise après un refus du fondement : une génération et jusqu'à deux contrôles de plus ; comptés dans la seule borne HAUTE.
APPELS_DE_REPRISE = {"generation": 1, "fondement": 2}

# Appels et fourchettes de jetons (entrée bas, entrée haut, sortie bas, sortie haut) d'UNE exécution du pipeline, d'après la configuration
# par défaut (10 passages notés de 2000 caractères au plus après le reranker, 5 passages de 2000 caractères injectés, génération bornée).
APPELS = {
    "classification": ("petit", (800, 2500, 30, 120)),
    "embedding": ("embedding", (10, 60, 0, 0)),
    "notation": ("petit", (1500, 7000, 100, 300)),
    "generation": ("principal", (1000, 3500, 100, 900)),
    "fondement": ("petit", (800, 3500, 20, 80)),
}


class TarifsInvalides(ValueError):
    pass


class TarifManquant(ValueError):
    """Un modèle consommé n'a pas de tarif : jamais un tarif nul silencieux."""


@dataclass(frozen=True)
class Tarifs:
    modeles: dict[str, tuple[float, float]]  # nom -> (USD par million entrée, USD par million sortie)
    web_par_appel_usd: float | None = None

    def manquants(self, noms: list[str]) -> list[str]:
        return sorted({n for n in noms if n not in self.modeles})

    def cout(self, modele: str | None, entree: int, sortie: int) -> float:
        if modele not in self.modeles:
            if entree or sortie:
                raise TarifManquant(f"tarif manquant pour le modèle « {modele} »")
            return 0.0
        e, s = self.modeles[modele]
        return (entree * e + sortie * s) / 1_000_000


def tarifs_simules() -> Tarifs:
    """Tarifs fictifs du mode simulé (1 USD par million de jetons) : seulement pour vérifier la machinerie, jamais un coût réel."""
    return Tarifs({"modele-principal-simule": (1.0, 1.0), "modele-petit-simule": (1.0, 1.0), "embedding-simule": (1.0, 1.0)}, None)


def charger_tarifs(chemin: Path | str = FICHIER_TARIFS) -> Tarifs:
    chemin = Path(chemin)
    if not chemin.exists():
        return Tarifs({})
    try:
        brut = yaml.safe_load(chemin.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise TarifsInvalides(f"tarifs.yaml : YAML invalide ({exc})") from exc
    if not isinstance(brut, dict):
        raise TarifsInvalides("tarifs.yaml : un dictionnaire est attendu")
    modeles: dict[str, tuple[float, float]] = {}
    for nom, valeurs in (brut.get("modeles") or {}).items():
        if not isinstance(valeurs, dict):
            raise TarifsInvalides(f"tarifs.yaml : le modèle `{nom}` attend entree_par_million_usd et sortie_par_million_usd")
        e, s = valeurs.get("entree_par_million_usd"), valeurs.get("sortie_par_million_usd")
        if e is None or s is None:
            continue  # tarif non renseigné : traité comme manquant
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0 for v in (e, s)):
            raise TarifsInvalides(f"tarifs.yaml : tarifs de `{nom}` invalides (nombres positifs ou nuls attendus)")
        modeles[str(nom)] = (float(e), float(s))
    web = (brut.get("recherche_web") or {}).get("par_appel_usd")
    if web is not None and (isinstance(web, bool) or not isinstance(web, (int, float)) or web < 0):
        raise TarifsInvalides("tarifs.yaml : `par_appel_usd` invalide")
    return Tarifs(modeles, None if web is None else float(web))


def cout_trace(trace: dict, tarifs: Tarifs) -> float:
    """Coût (USD) d'une trace : jetons de chaque étape x tarif du modèle de l'étape, plus les appels web si un tarif est renseigné."""
    total = 0.0
    for nom, etape in (trace.get("etapes") or {}).items():
        total += tarifs.cout(etape.get("modele"), etape.get("jetons_entree") or 0, etape.get("jetons_sortie") or 0)
        if nom == "web" and tarifs.web_par_appel_usd and etape.get("reel"):  # seuls les appels web RÉELS sont facturés (pas les fixtures)
            total += tarifs.web_par_appel_usd * (etape.get("appels") or 0)
    return total


def nombre_executions(questions, repetitions: int = 1) -> int:
    """Exécutions du pipeline : une par question, plus une par question précédente d'une question de suivi, par répétition."""
    return repetitions * sum(1 + len(q.contexte_precedent or []) for q in questions)


def estimer(questions, repetitions: int, noms_modeles: dict[str, str], tarifs: Tarifs) -> dict:
    """Appels et fourchette de jetons par question, d'après le jeu et la configuration, et coût estimé (bas, haut) ; aucun appel."""
    n = nombre_executions(questions, repetitions)
    appels = {nom: n for nom in APPELS}
    jetons = {nom: (n * b[0], n * b[1], n * b[2], n * b[3]) for nom, (_, b) in APPELS.items()}
    bas = haut = 0.0
    connus = not tarifs.manquants([noms_modeles.get(r) for r in ROLES if noms_modeles.get(r)])
    for nom, (role, _) in APPELS.items():
        if not connus:  # coût inconnu : jamais un tarif nul silencieux (l'appelant affiche « inconnu »)
            break
        modele = noms_modeles.get(role)
        eb, eh, sb, sh = jetons[nom]
        bas += tarifs.cout(modele, eb, sb)
        # estimation haute : chaque appel, reprise comprise, peut être refait une fois (nouvel essai)
        haut += tarifs.cout(modele, eh, sh) * (1 + APPELS_DE_REPRISE.get(nom, 0)) * ESSAIS_MAX
    return {
        "executions": n,
        "appels": appels,
        "jetons_par_execution": {nom: {"entree": [b[0], b[1]], "sortie": [b[2], b[3]]} for nom, (_, b) in APPELS.items()},
        "cout_usd": [round(bas, 4), round(haut, 4)],
        "note": "retries et reprise après un refus du fondement inclus dans la fourchette haute ; le web (jusqu'à un appel par question de décision mixte ou web) et le juge (story 7.7) ne sont pas inclus",
    }
