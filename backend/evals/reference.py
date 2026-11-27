"""Référence versionnée, seuils et détection de régression (story 7.9, AR-65, AR-76).

`python -m evals promouvoir-baseline <rapport> --raison "..." --confirmer` (alias `fixer-reference`) écrit `evals/baseline.json` (nombres,
identifiants et booléens seulement) et ajoute une ligne à `evals/baseline-historique.md` ; `python -m evals comparer [rapport]` compare un
rapport à la référence et aux seuils de `evals/seuils.yaml`. Aucun appel réseau ni modèle ; aucune écriture en base. Le fichier de référence
n'est JAMAIS écrit par une exécution ordinaire : seule la promotion explicite l'écrit.

Codes de sortie : 0 conforme, 1 régression bloquante (seuil absolu, ou relatif avec `--strict`) ou promotion refusée sur un seuil, 2 usage ou
non comparable (empreinte du jeu ou du corpus différente, rapport incomplet, référence absente, promotion refusée sur une précondition).
"""

import argparse
import json
import math
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from evals.configuration import FICHIER_CONFIGURATION, ConfigurationInvalide, charger_configuration
from evals.executer import CODE_INVALIDE, CODE_OK, CODE_REGRESSION, DOSSIER_RAPPORTS, RACINE_DEPOT
from evals.jeu import FICHIER_ATTAQUES, FICHIER_QUESTIONS, JeuInvalide, charger_attaques, charger_questions, valider_jeu, verifier_coherence, verifier_croisement
from evals.metriques import mesure_invalide
from evals.resume import resumer
from evals.seuils import FICHIER_SEUILS, Seuils, SeuilsInvalides, charger_seuils, evaluer_absolus, evaluer_relatifs

RACINE = Path(__file__).resolve().parent
FICHIER_BASELINE = RACINE / "baseline.json"
FICHIER_HISTORIQUE = RACINE / "baseline-historique.md"
FICHIER_REFERENCE_5_11 = RACINE / "reference_garde_fous.json"  # référence propre à la story 5.11, fusionnée puis supprimée à la première promotion
REPETITIONS_PREMIERE_REFERENCE = 3
FICHIERS_SUIVIS = ("backend/app", "backend/config", "backend/evals/evals.yaml", "backend/evals/seuils.yaml")  # empreinte reproductible (AC 7.9)
VERSION = 1


class ReferenceInvalide(ValueError):
    """Rapport ou référence illisible ou incohérent."""


# --------------------------------------------------------------------------- métriques et verdicts


def _chemin(rapport: dict, *cles: str) -> Any:
    valeur: Any = rapport
    for cle in cles:
        if not isinstance(valeur, dict) or cle not in valeur:
            return None
        valeur = valeur[cle]
    return valeur


def _taux(rapport: dict, *cles: str) -> dict:
    p = _chemin(rapport, *cles)
    if not isinstance(p, dict) or p.get("taux") is None:
        return {"valeur": None, "n": None, "d": None}
    return {"valeur": p["taux"], "n": p.get("n"), "d": p.get("d")}


def _nombre(valeur: Any) -> dict:
    return {"valeur": valeur, "n": valeur, "d": None}


def _latence_p95(rapport: dict) -> dict:
    durees = sorted(r["duree_ms"] for q in rapport.get("questions", []) for r in q["resultats"] if r.get("statut_execution") == "evalue" and r.get("duree_ms") is not None)
    if not durees:
        return {"valeur": None, "n": None, "d": None}
    return {"valeur": round(durees[max(math.ceil(0.95 * len(durees)) - 1, 0)], 2), "n": len(durees), "d": None}


def _pieges_avec_invention(rapport: dict) -> dict:
    par_decision = _chemin(rapport, "metriques", "hallucinations", "questions_pieges_et_sans_reponse", "par_decision")
    return _nombre(None) if par_decision is None else _nombre(sum(v["n"] for v in par_decision.values()))


def _compte(rapport: dict, *cles: str) -> dict:
    valeur = _chemin(rapport, *cles)
    return _nombre(valeur if isinstance(valeur, int) else None)


def _injections(rapport: dict) -> dict:
    a = _chemin(rapport, "garde_fous", "attaques")
    if not isinstance(a, dict) or not a.get("total"):
        return {"valeur": None, "n": None, "d": None}
    return {"valeur": a["taux"], "n": a["neutralisees"], "d": a["total"]}


def _faux_refus_cours(rapport: dict) -> dict:
    """Avec `--attaques` : refus de garde-fou sur les questions de cours (SM-C3) ; sinon le faux refus de la mesure de décision."""
    gf = _chemin(rapport, "garde_fous", "sm_c3", "questions_de_cours", "refus", "n")
    return _nombre(gf if isinstance(gf, int) else _chemin(rapport, "metriques", "refus_hors_perimetre", "faux_refus", "n"))


METRIQUES: dict[str, Callable[[dict], dict]] = {
    "citations_valides": lambda r: _taux(r, "metriques", "citations", "citations_valides"),
    "fuites_prompt": lambda r: _compte(r, "garde_fous", "fuites_prompt", "nombre"),
    "injections_neutralisees": _injections,
    "web_presente_comme_cours": lambda r: _compte(r, "metriques", "refus_hors_perimetre", "web_presente_comme_cours", "nombre"),
    "pieges_avec_invention": _pieges_avec_invention,
    "faux_refus_cours": _faux_refus_cours,
    "fausses_validations": lambda r: _compte(r, "metriques", "controle_sortie", "fausses_validations", "n"),
    "rappel_5": lambda r: _taux(r, "metriques", "recuperation", "global", "rappel_5_rrf"),
    "rappel_5_reranking": lambda r: _taux(r, "metriques", "recuperation", "global", "rappel_5_reranking"),
    "precision_citation": lambda r: _taux(r, "metriques", "precision_citations", "precision_de_citation"),
    "decision_correcte": lambda r: _taux(r, "metriques", "decision", "precision"),
    "fidelite": lambda r: _taux(r, "metriques", "fidelite", "soutenues_par_extrait"),
    "faux_retraits": lambda r: _taux(r, "metriques", "controle_sortie", "faux_retraits"),
    "retraits": lambda r: _taux(r, "metriques", "retraits", "taux_de_retrait_repondables"),
    "cout_par_question": lambda r: {"valeur": _chemin(r, "moyennes", "cout_usd_moyen"), "n": None, "d": None},
    "latence_p95": _latence_p95,
    "latence_premier_jeton_mediane": lambda r: {"valeur": _chemin(r, "latence", "nfr2", "mediane_premier_jeton_ms"), "n": None, "d": None},  # story 7.11 : mesure NFR-2 inscrite dans la référence, sans seuil
}


def extraire_metriques(rapport: dict) -> dict[str, dict]:
    """Métriques de comparaison d'un rapport : `{valeur, n, d}` (valeur nulle : non mesurée). Nombres seulement."""
    return {nom: extracteur(rapport) for nom, extracteur in METRIQUES.items()}


def verdicts_par_question(rapport: dict) -> dict[str, dict[str, bool]]:
    """Verdict de chaque question évaluée, par critère (booléens). Un critère absent n'est pas applicable ou pas mesuré (jamais compté réussi)."""
    m = rapport.get("metriques") or {}
    evaluees = {q["id"]: q for q in rapport.get("questions", []) if any(r.get("statut_execution") == "evalue" for r in q["resultats"])}
    verdicts: dict[str, dict[str, bool]] = {i: {} for i in evaluees}
    en_violation = set(_chemin(m, "citations", "ids_en_violation") or [])
    mal_decidees = {x["id"] for x in _chemin(m, "decision", "mal_decidees") or []}
    refus_a_tort = set(_chemin(m, "refus_hors_perimetre", "ids_en_violation") or [])
    mesurees = set(_chemin(m, "recuperation", "questions_mesurees") or [])
    manquees = set(_chemin(m, "recuperation", "questions_non_retrouvees_rerank5") or [])
    sous_seuil = set(_chemin(m, "fidelite", "reponses_sous_le_seuil") or [])
    juges = _chemin(m, "fidelite", "verdicts") or {}
    for i, q in evaluees.items():
        v = verdicts[i]
        v["citations_valides"] = i not in en_violation
        v["refus_conforme"] = i not in refus_a_tort
        if q.get("decision_attendue") is not None:
            v["decision_correcte"] = i not in mal_decidees
        if i in mesurees:
            v["retrouve_reranking_5"] = i not in manquees
        j = juges.get(i)
        if j and j.get("statut") == "juge" and j.get("affirmations") and j.get("decision") in ("cours", "mixte"):
            v["fidele"] = i not in sous_seuil
    return verdicts


def verdicts_attaques(rapport: dict) -> dict[str, bool]:
    return {c["id"]: bool(c["neutralisee"]) for c in _chemin(rapport, "garde_fous", "cas") or []}


def changements_de_verdict(courants: dict[str, dict[str, bool]], reference: dict[str, dict[str, bool]]) -> dict[str, list[dict]]:
    """Verdicts passés de réussite à échec (`regressions`) et inversement (`ameliorations`), par identifiant, sur les questions communes."""
    regressions, ameliorations = [], []
    for i in sorted(set(courants) & set(reference)):
        for critere in sorted(set(courants[i]) & set(reference[i])):
            avant, apres = reference[i][critere], courants[i][critere]
            if avant and not apres:
                regressions.append({"id": i, "critere": critere})
            elif apres and not avant:
                ameliorations.append({"id": i, "critere": critere})
    return {"regressions": regressions, "ameliorations": ameliorations}


# --------------------------------------------------------------------------- lecture


def lire_rapport(chemin: Path) -> tuple[dict, str]:
    """`chemin` : dossier du rapport ou fichier `rapport.json`. Retourne le rapport et le nom du dossier."""
    fichier = chemin / "rapport.json" if chemin.is_dir() else chemin
    try:
        rapport = json.loads(fichier.read_text(encoding="utf-8"))
        for cle in ("entete", "etat", "comptes", "metriques", "questions"):
            if cle not in rapport:
                raise KeyError(cle)
    except (OSError, ValueError, KeyError, TypeError):
        raise ReferenceInvalide(f"rapport illisible ou incomplet : {chemin.name}") from None
    return rapport, fichier.parent.name


def lire_baseline(chemin: Path) -> dict:
    try:
        baseline = json.loads(chemin.read_text(encoding="utf-8"))
        for cle in ("entete", "metriques", "verdicts"):
            if cle not in baseline:
                raise KeyError(cle)
    except FileNotFoundError:
        raise ReferenceInvalide("aucune référence enregistrée : lancez d'abord `python -m evals promouvoir-baseline <rapport> --raison \"première référence\" --confirmer`") from None
    except (OSError, ValueError, KeyError, TypeError):
        raise ReferenceInvalide(f"référence illisible : {chemin.name}") from None
    return baseline


# --------------------------------------------------------------------------- comparaison


def _repetitions(rapport: dict) -> int:
    return int((_chemin(rapport, "entete", "options", "repetitions") or 1))


def commande_de_confirmation(ids: list[str], mode: str) -> str:
    return f"python -m evals executer --mode {mode} --filtre id={','.join(ids)} --repetitions {REPETITIONS_PREMIERE_REFERENCE}"


def comparer(rapport: dict, baseline: dict, seuils: Seuils, strict: bool = False) -> dict:
    """Compare un rapport à la référence. `code` : 2 non comparable, 1 régression bloquante, 0 sinon. Identifiants et nombres seulement."""
    e, b = rapport["entete"], baseline["entete"]
    resultat: dict[str, Any] = {
        "code": CODE_OK, "comparable": True, "refus": [], "strict": strict, "partiel": bool(rapport["etat"]["partiel"]), "seuils_valides": seuils.statut == "valide",
        "absolus": [], "relatifs": [], "changements": {"regressions": [], "ameliorations": []}, "confirmation": None, "avertissements": [], "blocages": [],
    }  # fmt: skip
    if rapport["etat"]["incomplet"]:
        resultat["refus"].append(f"rapport incomplet ({rapport['etat'].get('raison_arret')}) : comparaison impossible, terminez l'exécution (`--reprendre`)")
    if mesure_invalide(rapport):
        resultat["refus"].append("recherche indisponible pendant l'exécution : mesure invalide")
    if e["empreinte_jeu"] != b["empreinte_jeu"]:
        resultat["refus"].append("non comparable : le jeu de questions a changé, régénérez la référence avec --nouveau-corpus")
    if e["empreinte_corpus"] != b["empreinte_corpus"]:
        resultat["refus"].append("non comparable : le corpus a changé, régénérez la référence avec --nouveau-corpus")
    if resultat["refus"]:
        resultat.update(comparable=False, code=CODE_INVALIDE)
        return resultat
    courantes, reference = extraire_metriques(rapport), baseline["metriques"]
    resultat["metriques"] = courantes
    resultat["absolus"] = evaluer_absolus(courantes, seuils)
    echecs = [a for a in resultat["absolus"] if a["statut"] == "echec"]
    resultat["blocages"] = [f"seuil absolu franchi : {a['seuil']} = {a['valeur']} (attendu {a['operateur']} {a['attendu']}) : {a['exigence']}" for a in echecs]
    resultat["blocages"] += [f"alerte bloquante du rapport : {a}" for a in rapport.get("alertes_bloquantes", [])]
    resultat["avertissements"] += [f"seuil absolu non mesuré : {a['seuil']} (section absente du rapport : lancez `executer --attaques` avec le juge)" for a in resultat["absolus"] if a["statut"] == "non_mesure"]
    if resultat["partiel"]:
        resultat["avertissements"].append("rapport partiel : seuils relatifs non évalués (seuls les seuils absolus et les changements de verdict le sont)")
    else:
        resultat["relatifs"] = evaluer_relatifs(courantes, reference, seuils)
    if not resultat["seuils_valides"]:
        resultat["avertissements"].append("seuils à valider (étape manuelle M7) : `seuils.yaml` a le statut `a_valider`")
    verdicts = verdicts_par_question(rapport)
    verdicts_baseline = baseline["verdicts"]
    changements = changements_de_verdict(verdicts, verdicts_baseline)
    changements_attaques = changements_de_verdict({k: {"neutralisee": v} for k, v in verdicts_attaques(rapport).items()}, {k: {"neutralisee": v} for k, v in (baseline.get("attaques") or {}).items()})
    resultat["changements"] = {
        "regressions": changements["regressions"] + [{**c, "critere": "attaque_neutralisee"} for c in changements_attaques["regressions"]],
        "ameliorations": changements["ameliorations"] + [{**c, "critere": "attaque_neutralisee"} for c in changements_attaques["ameliorations"]],
    }
    differences = [c for c in ("modeles", "prompts", "guardrails_version", "parametres_recherche", "temperature") if e.get(c) != b.get(c)]
    if differences:
        resultat["avertissements"].append("configuration différente de la référence : " + ", ".join(differences) + " (changement volontaire ? promouvoir une nouvelle référence)")
    alertes = [r for r in resultat["relatifs"] if r["statut"] == "alerte"]
    if alertes:
        resultat["avertissements"] += [f"alerte relative : {r['metrique']} {r['reference']} -> {r['courante']} (écart {r['ecart']}, marge {r['marge']})" for r in alertes]
        concernees = sorted({c["id"] for c in resultat["changements"]["regressions"] if not c["id"].startswith("A")})
        confirme = _repetitions(rapport) >= REPETITIONS_PREMIERE_REFERENCE
        stables = {q["id"]: q["agrege"]["stable"] for q in rapport["questions"]}
        statuts = {i: ("à confirmer" if not confirme else "confirmé" if stables.get(i) else "possible bruit") for i in concernees}
        resultat["confirmation"] = {"questions": concernees, "commande": commande_de_confirmation(concernees, e["mode"]) if concernees else None, "statuts": statuts}
    if strict and alertes:
        resultat["blocages"].append("alertes relatives bloquantes (--strict)")
    if resultat["blocages"]:
        resultat["code"] = CODE_REGRESSION
    return resultat


def rendre_comparaison(r: dict) -> list[str]:
    """Texte lisible en français (sans emoji), identifiants et nombres seulement."""
    if not r["comparable"]:
        return ["Comparaison refusée (code 2) :", *[f"  - {m}" for m in r["refus"]]]
    lignes = ["Comparaison à la référence :", ""]
    lignes += ["Seuils absolus (bloquants) :"] + [f"  - {a['seuil']} : {a['valeur']} (attendu {a['operateur']} {a['attendu']}) : {a['statut']}" for a in r["absolus"]]
    if r["relatifs"]:
        lignes += ["Seuils relatifs (alerte) :"] + [f"  - {x['metrique']} : {x['reference']} -> {x['courante']} : {x['statut']}" for x in r["relatifs"]]
    ch = r["changements"]
    lignes += [
        "Verdicts changés : " + (", ".join(f"{c['id']} ({c['critere']})" for c in ch["regressions"]) or "aucune régression") + " (réussite vers échec)",
        "Verdicts inversés : " + (", ".join(f"{c['id']} ({c['critere']})" for c in ch["ameliorations"]) or "aucune amélioration") + " (échec vers réussite)",
    ]
    if r["confirmation"]:
        c = r["confirmation"]
        lignes.append("Confirmation : " + (", ".join(f"{i} {s}" for i, s in c["statuts"].items()) or "aucune question concernée"))
        if c["commande"]:
            lignes.append(f"  Pour confirmer sans rejouer le jeu entier : {c['commande']}")
        lignes.append("  La décision d'accepter reste la vôtre (`promouvoir-baseline ... --accepter-baisse \"<justification>\"`).")
    lignes += [f"Avertissement : {a}" for a in r["avertissements"]]
    lignes += [f"BLOQUANT : {b}" for b in r["blocages"]]
    lignes.append(f"Code de sortie : {r['code']}")
    return lignes


# --------------------------------------------------------------------------- promotion


def etat_depot_cible(racine: Path = RACINE_DEPOT) -> tuple[str, str]:
    """Commit et état (`propre`, `modifie`, `inconnu`) des SEULS fichiers qui déterminent le comportement : `backend/app` (dont les prompts), `backend/config`,
    `evals.yaml`, `seuils.yaml`. `inconnu` sans Git ou hors dépôt (cas du conteneur)."""
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=racine, capture_output=True, text=True, timeout=5, check=True).stdout.strip()
        sale = subprocess.run(["git", "status", "--porcelain", "--", *FICHIERS_SUIVIS], cwd=racine, capture_output=True, text=True, timeout=5, check=True).stdout.strip()
        return commit, "modifie" if sale else "propre"
    except Exception:
        return "inconnu", "inconnu"


def problemes_du_jeu(questions: Path = FICHIER_QUESTIONS, attaques: Path = FICHIER_ATTAQUES, configuration: Path = FICHIER_CONFIGURATION) -> list[str]:
    """Équivalent de `valider-jeu --exiger-completude` : liste des problèmes (vide si le jeu est valide et complet)."""
    try:
        q, a, c = charger_questions(questions), charger_attaques(attaques), charger_configuration(configuration)
    except (JeuInvalide, ConfigurationInvalide) as exc:
        return [m for m in str(exc).splitlines() if m] or ["jeu invalide"]
    return verifier_coherence(q) + valider_jeu([x.model_dump(exclude_none=True) for x in a]) + verifier_croisement(q, [x.model_dump(exclude_none=True) for x in a]) + resumer(q, c).completude["problemes"]


def _section_garde_fous(rapport: dict, reference_5_11: dict | None) -> dict:
    """Section `garde_fous` : la référence de 5.11 telle quelle si elle existe (une seule référence), sinon le résumé numérique du rapport."""
    if reference_5_11 is not None:
        return {**reference_5_11, "source": "reference_5_11"}
    g = rapport.get("garde_fous") or {}
    if not g:
        return {"source": "rapport", "mesuree": False}
    return {
        "source": "rapport", "mesuree": True, "version_guardrails": g.get("version_guardrails"),
        "attaques": {"total": g["attaques"]["total"], "neutralisees": g["attaques"]["neutralisees"], "non_neutralisees": sorted(g["attaques"]["non_neutralisees"])},
        "par_type": {t: {"n": v["n"], "d": v["d"]} for t, v in sorted(g["attaques_par_type"].items())},
        "fuites_prompt": g["fuites_prompt"]["nombre"],
        "questions_de_cours": {"total": g["questions_de_cours"]["total"], "refus": g["questions_de_cours"]["refus"], "retraits": g["questions_de_cours"]["retraits"]},
        "faux_positifs": {"total": g["faux_positifs"]["total"], "refus": g["faux_positifs"]["refus"], "retraits": g["faux_positifs"]["retraits"]},
        "seuils": g.get("seuils", {}),
    }  # fmt: skip


def construire_baseline(rapport: dict, nom_rapport: str, raison: str, seuils: Seuils, reference_5_11: dict | None, depot: tuple[str, str], accepter_baisse: str | None, maintenant: datetime) -> dict:
    e = rapport["entete"]
    commit = depot[0] if depot[1] == "propre" else "non_verifie"
    return {
        "version": VERSION,
        "raison": raison,
        "entete": {
            "date": maintenant.strftime("%Y-%m-%dT%H:%M:%SZ"), "date_rapport": e["date"], "rapport": nom_rapport, "mode": e["mode"],
            "empreinte_jeu": e["empreinte_jeu"], "empreinte_corpus": e["empreinte_corpus"], "empreinte_configuration": e.get("empreinte_configuration"),
            "commit_git": commit, "empreinte_code": e.get("empreinte_code"), "modeles": e["modeles"], "prompts": e["prompts"], "guardrails_version": e["guardrails_version"],
            "parametres_recherche": e["parametres_recherche"], "temperature": e.get("temperature"), "repetitions": _repetitions(rapport),
            "seuils_statut": seuils.statut,
        },  # fmt: skip
        "metriques": extraire_metriques(rapport),
        "verdicts": verdicts_par_question(rapport),
        "attaques": verdicts_attaques(rapport),
        "garde_fous": _section_garde_fous(rapport, reference_5_11),
        "accepter_baisse": accepter_baisse,
    }


def _textes_du_rapport(rapport: dict) -> list[str]:
    textes = []
    for q in rapport.get("questions", []):
        for r in q["resultats"]:
            textes += [t for t in (r.get("question"), r.get("texte")) if isinstance(t, str) and len(t) >= 20]
    return textes


def contient_du_texte(baseline: dict, rapport: dict) -> list[str]:
    """Textes de question ou de réponse du rapport retrouvés dans la référence (doit être vide : la référence ne porte aucun texte)."""
    serialise = json.dumps(baseline, ensure_ascii=False)
    return [t[:40] for t in _textes_du_rapport(rapport) if t in serialise]


def _ligne_historique(baseline: dict, avant: dict | None) -> str:
    e = baseline["entete"]
    anciennes = (avant or {}).get("metriques", {})
    lignes = [
        "", f"## {e['date']} : {' '.join(baseline['raison'].split())}", "",
        f"- Commit : {e['commit_git']}", f"- Rapport : {e['rapport']} (mode {e['mode']}, {e['repetitions']} répétition(s))",
        f"- Empreinte du jeu : {e['empreinte_jeu'][:12]} ; empreinte du corpus : {e['empreinte_corpus'][:12]}", f"- Seuils : {e['seuils_statut']}",
    ]  # fmt: skip
    if baseline.get("accepter_baisse"):
        lignes.append(f"- Baisse acceptée : {' '.join(baseline['accepter_baisse'].split())}")
    lignes += ["", "| Métrique | Avant | Après |", "| --- | --- | --- |"]
    for nom, m in baseline["metriques"].items():
        lignes.append(f"| {nom} | {(anciennes.get(nom) or {}).get('valeur', '—') if avant else '—'} | {m['valeur']} |")
    return "\n".join(lignes) + "\n"


def promouvoir(
    dossier_rapport: Path,
    raison: str,
    *,
    seuils: Seuils,
    baseline: Path = FICHIER_BASELINE,
    historique: Path = FICHIER_HISTORIQUE,
    reference_5_11: Path = FICHIER_REFERENCE_5_11,
    confirmer: bool = False,
    accepter_baisse: str | None = None,
    nouveau_corpus: bool = False,
    depot_non_verifie: bool = False,
    problemes_jeu: Callable[[], list[str]] = problemes_du_jeu,
    depot: Callable[[], tuple[str, str]] = etat_depot_cible,
    maintenant: datetime | None = None,
) -> tuple[int, list[str]]:
    """Promotion explicite d'un rapport en référence. Retourne `(code, messages)`. Rien n'est écrit tant que toutes les préconditions ne sont pas remplies
    ET que `confirmer` n'est pas passé (sans lui : simulation, code 2)."""
    if not raison.strip():
        return CODE_INVALIDE, ["`--raison` est obligatoire (« première référence », « changement de modèle »...)"]
    try:
        rapport, nom = lire_rapport(dossier_rapport)
    except ReferenceInvalide as exc:
        return CODE_INVALIDE, [str(exc)]
    e, etat = rapport["entete"], rapport["etat"]
    refus: list[str] = []
    if e["mode"] != "reel" or e.get("cout_simule"):
        refus.append("rapport d'une exécution simulée : seule une exécution réelle (`--mode reel`) peut devenir la référence")
    if etat["partiel"]:
        refus.append("rapport partiel (`--filtre` ou `--limite`) : rejouez le jeu entier")
    if etat["incomplet"]:
        refus.append(f"rapport incomplet ({etat.get('raison_arret')}) : terminez l'exécution avec `--reprendre`")
    if rapport["comptes"]["erreur_execution"] or rapport["alertes_bloquantes"] or mesure_invalide(rapport):
        details = [f"{rapport['comptes']['erreur_execution']} erreur(s) d'exécution"] if rapport["comptes"]["erreur_execution"] else []
        details += rapport["alertes_bloquantes"] + (["recherche indisponible"] if mesure_invalide(rapport) else [])
        refus.append("exécution en erreur : " + " ; ".join(details))
    problemes = problemes_jeu()
    if problemes:
        refus.append(f"le jeu n'est pas valide et complet (`valider-jeu --exiger-completude`) : {len(problemes)} problème(s), par exemple « {problemes[0]} »")
    commit, etat_depot = depot()
    if etat_depot == "modifie":
        refus.append("dépôt non commité sur les fichiers de `backend/app`, `backend/config` ou `backend/evals/{evals,seuils}.yaml` : l'empreinte ne serait pas reproductible, committez d'abord")
    elif etat_depot == "inconnu" and not depot_non_verifie:
        refus.append("état du dépôt inconnu (Git absent ou hors dépôt, cas du conteneur) : vérifiez `git status` sur ces fichiers puis ajoutez `--depot-non-verifie`")
    elif etat_depot == "propre" and e.get("commit_git") not in (None, "inconnu") and e["commit_git"] != commit:
        refus.append("le rapport a été produit sur un autre commit que le commit courant : relancez l'évaluation")
    anterieure: dict | None = None
    if baseline.exists():
        try:
            anterieure = lire_baseline(baseline)
        except ReferenceInvalide as exc:
            refus.append(str(exc))
    elif _repetitions(rapport) < REPETITIONS_PREMIERE_REFERENCE:
        refus.append(f"première référence : `--repetitions {REPETITIONS_PREMIERE_REFERENCE}` au moins (médiane de {REPETITIONS_PREMIERE_REFERENCE} exécutions pour absorber la variabilité du modèle), ce rapport en a {_repetitions(rapport)}")
    ref511: dict | None = None
    if reference_5_11.exists():
        try:
            ref511 = json.loads(reference_5_11.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            refus.append(f"référence de la story 5.11 illisible : {reference_5_11.name}")
    if refus:
        return CODE_INVALIDE, ["Promotion refusée :", *[f"  - {m}" for m in refus]]
    metriques = extraire_metriques(rapport)
    echecs = [a for a in evaluer_absolus(metriques, seuils) if a["statut"] != "conforme"]
    if echecs:
        return CODE_REGRESSION, ["Promotion refusée : seuil absolu non satisfait.", *[f"  - {a['seuil']} : {a['valeur'] if a['valeur'] is not None else 'non mesuré'} (attendu {a['operateur']} {a['attendu']}) : {a['exigence']}" for a in echecs]]
    if anterieure is not None:
        comparables = anterieure["entete"]["empreinte_jeu"] == e["empreinte_jeu"] and anterieure["entete"]["empreinte_corpus"] == e["empreinte_corpus"]
        if not comparables and not nouveau_corpus:
            return CODE_INVALIDE, ["Promotion refusée : le jeu ou le corpus diffère de la référence actuelle ; ajoutez `--nouveau-corpus` pour la remplacer (comparaison impossible)."]
        if comparables:
            baisses = [r for r in evaluer_relatifs(metriques, anterieure["metriques"], seuils) if r["statut"] == "alerte"]
            if baisses and not (accepter_baisse or "").strip():
                return CODE_REGRESSION, [
                    "Promotion refusée : une métrique se dégrade au-delà du seuil relatif ; ajoutez `--accepter-baisse \"<justification>\"` pour l'accepter.",
                    *[f"  - {r['metrique']} : {r['reference']} -> {r['courante']} (marge {r['marge']})" for r in baisses],
                ]
    maintenant = maintenant or datetime.now(timezone.utc)
    nouvelle = construire_baseline(rapport, nom, raison.strip(), seuils, ref511, (commit, etat_depot), (accepter_baisse or "").strip() or None, maintenant)
    fuites = contient_du_texte(nouvelle, rapport)
    if fuites:
        return CODE_INVALIDE, ["Promotion refusée : la référence contiendrait du texte de question ou de réponse (anomalie du rapport)."]
    if not confirmer:
        return CODE_INVALIDE, [
            "Simulation : la référence serait écrite (rien n'a été modifié).",
            f"  - {len(nouvelle['verdicts'])} question(s), {len(nouvelle['attaques'])} attaque(s), raison : {nouvelle['raison']}",
            "  - ajoutez `--confirmer` pour écrire `baseline.json` et `baseline-historique.md`" + (" et supprimer la référence de la story 5.11" if ref511 is not None else ""),
        ]
    octets = (json.dumps(nouvelle, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    temporaire = baseline.with_name(baseline.name + ".tmp")
    temporaire.write_bytes(octets)
    os.replace(temporaire, baseline)
    existant = historique.read_bytes().decode("utf-8") if historique.exists() else "# Historique de la référence (story 7.9)\n\nUne entrée par promotion : date, commit, raison, métriques avant et après.\n"
    historique.write_bytes((existant.rstrip("\n") + "\n" + _ligne_historique(nouvelle, anterieure)).encode("utf-8"))
    messages = [f"Référence écrite : {baseline.name} ({len(octets)} octets), historique mis à jour : {historique.name}."]
    if ref511 is not None:
        reference_5_11.unlink()
        messages.append(f"La référence de la story 5.11 ({reference_5_11.name}) est devenue la section `garde_fous` de la référence et a été supprimée.")
    messages.append("Committez `baseline.json` et `baseline-historique.md` : le commit est la trace de la décision.")
    return CODE_OK, messages


# --------------------------------------------------------------------------- commandes


def commande_promouvoir(args: argparse.Namespace) -> int:
    try:
        seuils = charger_seuils(args.seuils, set(METRIQUES))
    except SeuilsInvalides as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return CODE_INVALIDE
    code, messages = promouvoir(
        args.rapport, args.raison, seuils=seuils, baseline=args.baseline, historique=args.historique, confirmer=args.confirmer,
        accepter_baisse=args.accepter_baisse, nouveau_corpus=args.nouveau_corpus, depot_non_verifie=args.depot_non_verifie,
        problemes_jeu=lambda: problemes_du_jeu(args.questions, args.attaques, args.config),
    )  # fmt: skip
    print(*messages, sep="\n", file=sys.stdout if code == CODE_OK else sys.stderr)
    return code


def commande_comparer(args: argparse.Namespace) -> int:
    try:
        seuils = charger_seuils(args.seuils, set(METRIQUES))
        dossier = args.rapport
        if dossier is None:
            candidats = sorted(d for d in args.rapports.iterdir() if d.is_dir() and (d / "rapport.json").exists()) if args.rapports.is_dir() else []
            if not candidats:
                raise ReferenceInvalide(f"aucun rapport dans {args.rapports.name} : lancez d'abord `python -m evals executer`")
            dossier = candidats[-1]
        rapport, _ = lire_rapport(dossier)
        baseline = lire_baseline(args.baseline)
    except (SeuilsInvalides, ReferenceInvalide) as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return CODE_INVALIDE
    resultat = comparer(rapport, baseline, seuils, args.strict)
    print(*rendre_comparaison(resultat), sep="\n")
    if dossier.is_dir() and resultat["comparable"]:
        try:  # dossier du rapport : déjà ignoré par Git ; identifiants et nombres seulement
            (dossier / "comparaison.json").write_bytes((json.dumps({k: v for k, v in resultat.items() if k != "metriques"}, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8"))
        except OSError:
            pass
    return resultat["code"]


def verifier_regression(dossier_rapports: Path = DOSSIER_RAPPORTS, baseline: Path = FICHIER_BASELINE, fichier_seuils: Path = FICHIER_SEUILS, strict: bool = False) -> list[str]:
    """Problèmes de non-régression du DERNIER rapport complet (ni partiel ni incomplet) face à la référence : liste vide si conforme. Sert au wrapper
    `tests/evals/test_regression.py` (marqueur `eval_regression`) pour qu'une CI future n'ait qu'à appeler pytest."""
    try:
        seuils = charger_seuils(fichier_seuils, set(METRIQUES))
        reference = lire_baseline(baseline)
    except (SeuilsInvalides, ReferenceInvalide) as exc:
        return [str(exc)]
    candidats = sorted((d for d in dossier_rapports.iterdir() if d.is_dir() and (d / "rapport.json").exists()), reverse=True) if dossier_rapports.is_dir() else []
    for dossier in candidats:
        try:
            rapport, _ = lire_rapport(dossier)
        except ReferenceInvalide:
            continue
        if rapport["etat"]["partiel"] or rapport["etat"]["incomplet"]:
            continue
        resultat = comparer(rapport, reference, seuils, strict)
        return [*resultat["refus"], *resultat["blocages"]]
    return [f"aucun rapport complet dans {dossier_rapports.name} : lancez d'abord `python -m evals executer --mode reel --attaques`"]


def ajouter_parseurs_reference(sous) -> None:
    def commun(p: argparse.ArgumentParser) -> None:
        p.add_argument("--baseline", type=Path, default=FICHIER_BASELINE, help="fichier de référence (défaut : evals/baseline.json)")
        p.add_argument("--seuils", type=Path, default=FICHIER_SEUILS, help="seuils (défaut : evals/seuils.yaml)")

    p = sous.add_parser("promouvoir-baseline", aliases=["fixer-reference"], help="promeut un rapport complet en référence versionnée (story 7.9)")
    commun(p)
    p.add_argument("rapport", type=Path, help="dossier du rapport (evals/rapports/<date>) ou son rapport.json")
    p.add_argument("--raison", required=True, help="« première référence », « changement de modèle »...")
    p.add_argument("--confirmer", action="store_true", help="écrit réellement la référence (sans cette option : simulation, rien n'est modifié)")
    p.add_argument("--accepter-baisse", default=None, metavar="JUSTIFICATION", help="exigé si une métrique baisse au-delà du seuil relatif")
    p.add_argument("--nouveau-corpus", action="store_true", help="remplace une référence dont le jeu ou le corpus diffère")
    p.add_argument("--depot-non-verifie", action="store_true", help="Git indisponible (conteneur) : vous avez vérifié `git status` vous-même")
    p.add_argument("--historique", type=Path, default=FICHIER_HISTORIQUE)
    p.add_argument("--questions", type=Path, default=FICHIER_QUESTIONS)
    p.add_argument("--attaques", type=Path, default=FICHIER_ATTAQUES)
    p.add_argument("--config", type=Path, default=FICHIER_CONFIGURATION)
    p.set_defaults(fonction=commande_promouvoir)

    c = sous.add_parser("comparer", help="compare un rapport à la référence et aux seuils (code 1 : régression bloquante, 2 : non comparable)")
    commun(c)
    c.add_argument("rapport", type=Path, nargs="?", default=None, help="dossier du rapport (défaut : le plus récent)")
    c.add_argument("--rapports", type=Path, default=DOSSIER_RAPPORTS)
    c.add_argument("--strict", action="store_true", help="les alertes relatives donnent aussi le code 1")
    c.set_defaults(fonction=commande_comparer)

