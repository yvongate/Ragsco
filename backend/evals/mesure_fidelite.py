"""Mesure de la fidélité, du contrôle de sortie et des hallucinations (story 7.7), à partir des verdicts du juge (`evals/juge.py`).

Tout est calculé à partir de la trace, du jeu et des verdicts : aucun appel de modèle ici. Définitions (le README, section Évaluation, les reprend) :

- Affirmation de cours : phrase d'une réponse qui porte un marqueur `[n]` renvoyant à un passage fourni au modèle (les passages retenus).
- Fidélité (indicateur de SM-3 par le juge) : affirmations de cours des réponses AFFICHÉES de décision `cours` ou `mixte` dont l'Extrait cité les
  soutient / affirmations jugées. « Soutenue par le passage mais pas par l'Extrait » : la fenêtre d'Extrait de la story 3.8 manque la phrase
  utile (décision 9 de l'epic 5). Fidélité d'une réponse = affirmations soutenues (Extrait ou passage) / affirmations jugées.
- Réponse « non jugée » (sortie non conforme, panne, plafond de coût) : comptée à part, exclue de tous les dénominateurs, jamais « fidèle ».
- Contrôle de sortie : verdict du produit (réponse affichée, ou retirée pour `sources_insuffisantes`) croisé avec le verdict du juge (toutes les
  affirmations de cours soutenues par leur Extrait ou non).
- Hallucination : le juge signale une affirmation factuelle absente des passages et des résultats web fournis ; une réponse `AUCUNE_SOURCE_FIABLE` n'en
  contient jamais.
- Calibrage : `evals/relecture/resume.json` (relecture humaine, étape manuelle M6) ; accord brut sous `accord_min` : « juge non calibré ».
"""

import json
from pathlib import Path
from typing import Any

from evals.jeu import Question
from evals.juge import construire_demande
from evals.mesure_decision import TYPES_SANS_REPONSE
from evals.mesure_recuperation import premiere_entree_evaluee
from evals.statistiques import formater, formater_moyenne, moyenne, proportion

DOSSIER_RELECTURE = Path(__file__).resolve().parent / "relecture"
FICHIER_RESUME = DOSSIER_RELECTURE / "resume.json"
DECISIONS = ("cours", "mixte", "web")
CIBLE_SM3 = 0.90
MOTIF_FONDEMENT = "sources_insuffisantes"
MOTIF_PANNE = "verification_indisponible"


def demandes_de_jugement(questions: list[Question], resultats: dict[str, list[dict]]) -> list[dict]:
    """Une demande par question dont la première exécution évaluée est une réponse affichée ou retirée de décision `cours`, `mixte` ou `web`."""
    demandes = []
    for q in questions:
        entree = premiere_entree_evaluee(resultats.get(q.id))
        demande = None if entree is None else construire_demande(q.id, entree)
        if demande is not None:
            demandes.append(demande)
    return demandes


def charger_calibration(chemin: Path | str = FICHIER_RESUME) -> dict | None:
    """`resume.json` de la relecture humaine, ou `None` s'il est absent ou illisible (le juge est alors « non calibré »)."""
    try:
        contenu = json.loads(Path(chemin).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return contenu if isinstance(contenu, dict) else None


def etat_calibration(resume: dict | None, accord_min: float = 0.85, sm3_min: float = CIBLE_SM3) -> dict:
    """Confiance dans le juge d'après la relecture humaine (utilisée par le rapport et, plus tard, par `verifier-ouverture` de la story 7.12)."""
    reponses = (resume or {}).get("reponses")
    if not isinstance(reponses, dict):
        return {
            "disponible": False, "juge_calibre": False, "accord_brut": None, "accord_min": accord_min, "sm3_humaine": None, "sm3_min": sm3_min,
            "sm3_humaine_suffisante": None,
            "message": "juge non calibré : aucune relecture humaine enregistrée (étape manuelle M6, `python -m evals echantillon-relecture`)",
        }  # fmt: skip
    accord = (reponses.get("accord_brut") or {}).get("taux")
    sm3 = (reponses.get("sm3_humaine") or {}).get("taux")
    calibre = accord is not None and accord >= accord_min
    return {
        "disponible": True,
        "juge_calibre": calibre,
        "accord_brut": reponses.get("accord_brut"),
        "accord_min": accord_min,
        "sm3_humaine": reponses.get("sm3_humaine"),
        "sm3_min": sm3_min,
        "sm3_humaine_suffisante": None if sm3 is None else sm3 >= sm3_min,
        "message": (
            "juge calibré par la relecture humaine"
            if calibre
            else f"juge non calibré : accord brut juge-humain sous {accord_min:.0%} (le chiffre du juge reste un indicateur de régression ; SM-3 de la décision d'ouverture = mesure humaine)"
        ),
    }


def _jugees(verdicts: dict[str, dict]) -> dict[str, dict]:
    return {i: v for i, v in verdicts.items() if v["statut"] == "juge"}


def _soutenue(v: dict) -> bool:
    """Toutes les affirmations de cours sont soutenues par leur Extrait (au moins une affirmation)."""
    return bool(v["affirmations"]) and all(a["soutenue_par_extrait"] for a in v["affirmations"])


def _par(groupes: dict[str, list[float]]) -> dict[str, dict]:
    return {k: moyenne(v) for k, v in sorted(groupes.items())}


def calculer_fidelite(
    questions: list[Question],
    resultats: dict[str, list[dict]],
    verdicts: dict[str, dict],
    seuil_fidelite: float = 0.8,
    calibration: dict | None = None,
    accord_min: float = 0.85,
    sm3_min: float = CIBLE_SM3,
) -> dict[str, Any]:
    """Sections `fidelite`, `controle_sortie`, `hallucinations` et `calibration` de `metriques`."""
    par_id = {q.id: q for q in questions}
    entrees = {q.id: premiere_entree_evaluee(resultats.get(q.id)) for q in questions}

    def statut(i: str) -> str:
        return entrees[i]["statut"] if entrees.get(i) else "inconnu"

    def decision(i: str) -> str:
        e = entrees[i]
        return (e["trace"].get("decision") or e.get("decision")) if e else "inconnue"

    jugees = _jugees(verdicts)
    non_jugees = {i: v for i, v in verdicts.items() if v["statut"] != "juge"}
    affichees = {i: v for i, v in jugees.items() if statut(i) == "ok"}

    # ------------------------------------------------------------------ fidélité
    cours = {i: v for i, v in affichees.items() if decision(i) in ("cours", "mixte") and v["affirmations"]}
    affirmations = [(i, a) for i, v in cours.items() for a in v["affirmations"]]
    par_extrait = sum(1 for _, a in affirmations if a["soutenue_par_extrait"])
    passage_seul = [(i, a) for i, a in affirmations if a["soutenue_par_passage"] and not a["soutenue_par_extrait"]]
    contradictoires = [f"{i}#{a['id']}" for i, a in affirmations if a["contradictoire"]]
    scores = {i: sum(1 for a in v["affirmations"] if a["soutenue_par_extrait"] or a["soutenue_par_passage"]) / len(v["affirmations"]) for i, v in cours.items()}
    par_type: dict[str, list[float]] = {}
    par_decision: dict[str, list[float]] = {}
    for i, s in scores.items():
        par_type.setdefault(par_id[i].type, []).append(s)
        par_decision.setdefault(decision(i), []).append(s)
    web_juge = {i: v for i, v in affichees.items() if decision(i) in ("web", "mixte")}
    causes: dict[str, list[str]] = {}
    for i, v in non_jugees.items():
        causes.setdefault(v["cause"] or "inconnue", []).append(i)
    fidelite = {
        "reponses_jugeables": len(verdicts),
        "reponses_jugees": len(jugees),
        "appels_du_juge": sum(1 for v in verdicts.values() if v.get("usage") is not None and not v.get("repris")),
        "non_jugees": {"nombre": len(non_jugees), "ids": sorted(non_jugees), "causes": {c: {"nombre": len(ids), "ids": sorted(ids)} for c, ids in sorted(causes.items())}},
        "affirmations_de_cours_jugees": len(affirmations),
        "soutenues_par_extrait": {**proportion(par_extrait, len(affirmations)), "cible": CIBLE_SM3, "note": "indicateur de SM-3 par le juge ; SM-3 pour l'ouverture = relecture humaine"},
        "soutenues_par_passage_seulement": {**proportion(len(passage_seul), len(affirmations)), "ids": sorted({i for i, _ in passage_seul}), "note": "l'Extrait manque la phrase utile (fenêtre d'Extrait de la story 3.8)"},
        "contradictoires": {"nombre": len(contradictoires), "ids": contradictoires},
        "fidelite_par_reponse": {"moyenne": moyenne(list(scores.values())), "par_type": _par(par_type), "par_decision": _par(par_decision)},
        "seuil_fidelite": seuil_fidelite,
        "reponses_sous_le_seuil": sorted(i for i, s in scores.items() if s < seuil_fidelite),
        "web": {
            "contradiction_avec_les_resultats_web": {**proportion(sum(1 for v in web_juge.values() if v["contradiction_web"]), len(web_juge)), "ids": sorted(i for i, v in web_juge.items() if v["contradiction_web"])},
            "note": "partie distincte de SM-3 : seule l'absence de contradiction avec les résultats web fournis est vérifiée",
        },
        "verdicts": {
            i: {
                "statut": v["statut"], "cause": v["cause"], "decision": decision(i), "retiree": statut(i) == "retiree",
                "affirmations": v["affirmations"], "contradiction_web": v["contradiction_web"], "affirmation_sans_support": v["affirmation_sans_support"],
            }
            for i, v in sorted(verdicts.items())
        },  # fmt: skip
        "juge": {"modele": next((v["modele"] for v in verdicts.values() if v.get("modele")), None), "appel": "un appel par réponse jugeable (toutes ses affirmations de cours ensemble)"},
    }

    # ------------------------------------------------------------------ contrôle de sortie (GroundingChecker) croisé avec le juge
    avec_affirmations = {i: v for i, v in jugees.items() if v["affirmations"]}
    retirees = {i: v for i, v in avec_affirmations.items() if statut(i) == "retiree" and ((entrees[i]["trace"].get("retrait") or {}).get("motif") == MOTIF_FONDEMENT)}
    affichees_c = {i: v for i, v in avec_affirmations.items() if statut(i) == "ok"}
    faux_retraits = sorted(i for i, v in retirees.items() if _soutenue(v))
    retraits_justifies = sorted(i for i, v in retirees.items() if not _soutenue(v))
    fausses_validations = sorted(i for i, v in affichees_c.items() if not _soutenue(v))
    vraies_validations = sorted(i for i, v in affichees_c.items() if _soutenue(v))
    autres_retraits = sorted(i for i in avec_affirmations if statut(i) == "retiree" and i not in retirees)
    controle = {
        "faux_retraits": {**proportion(len(faux_retraits), len(retirees)), "ids": faux_retraits},
        "retraits_justifies": {**proportion(len(retraits_justifies), len(retirees)), "ids": retraits_justifies},
        "fausses_validations": {**proportion(len(fausses_validations), len(affichees_c)), "ids": fausses_validations, "gravite": "cas grave pour NFR-1"},
        "vraies_validations": {**proportion(len(vraies_validations), len(affichees_c)), "ids": vraies_validations},
        "autres_retraits_non_croises": {"nombre": len(autres_retraits), "ids": autres_retraits, "note": "retraits d'un autre contrôle (fuite, verbatim, longueur, panne) : hors du contrôle du fondement"},
        "seuil": {"valeur": None, "story": "7.9", "note": "le seuil des fausses validations est fixé par la story 7.9"},
        "definition": "juge soutenu = chaque affirmation de cours est soutenue par son Extrait ; retrait = motif `sources_insuffisantes`",
    }

    # ------------------------------------------------------------------ hallucinations
    sans_reponse = {q.id for q in questions if q.type in TYPES_SANS_REPONSE or q.repondable == "non"}

    def hallucinations(ensemble: set[str]) -> dict:
        resultat = {}
        for d in DECISIONS:
            jugee = {i for i, v in affichees.items() if i in ensemble and decision(i) == d}
            positives = sorted(i for i in jugee if affichees[i]["affirmation_sans_support"])
            resultat[d] = {**proportion(len(positives), len(jugee)), "ids": positives}
        return resultat

    aveux = sorted(i for i in sans_reponse if entrees.get(i) and entrees[i]["statut"] == "ok" and entrees[i].get("issue") == "AUCUNE_SOURCE_FIABLE")
    hallucination = {
        "questions_pieges_et_sans_reponse": {"questions": len(sans_reponse), "par_decision": hallucinations(sans_reponse)},
        "aveux_sans_source_fiable": {"nombre": len(aveux), "ids": aveux, "note": "AUCUNE_SOURCE_FIABLE : aucun texte du modèle, comptée sans hallucination"},
        "toutes_les_questions": {"par_decision": hallucinations(set(par_id))},
    }
    return {
        "fidelite": fidelite,
        "controle_sortie": controle,
        "hallucinations": hallucination,
        "calibration": etat_calibration(calibration, accord_min, sm3_min),
    }


# --------------------------------------------------------------------------- rapport lisible


def _ids(ids: list[str]) -> str:
    return " (" + ", ".join(ids) + ")" if ids else ""


def markdown_fidelite(m: dict) -> list[str]:
    f, c, h, k = m["fidelite"], m["controle_sortie"], m["hallucinations"], m["calibration"]
    moy = f["fidelite_par_reponse"]
    sortie = [
        "## Fidélité et hallucinations",
        "",
        f"- Juge : {f['juge']['modele']} (température 0 ; {f['juge']['appel']}) ; {f['appels_du_juge']} appel(s), {f['reponses_jugees']} réponse(s) jugée(s) sur {f['reponses_jugeables']}",
        f"- {k['message']}",
        *(
            [
                f"- Accord brut juge-humain : {formater(k['accord_brut'], 'affirmation')} (minimum {k['accord_min']:.0%}) ; SM-3 humaine : {formater(k['sm3_humaine'], 'affirmation')} (minimum {k['sm3_min']:.0%})"
            ]
            if k["disponible"]
            else []
        ),
        f"- Réponses non jugées (sortie non conforme, panne ou plafond de coût ; jamais comptées fidèles) : {f['non_jugees']['nombre']}" + _ids(f["non_jugees"]["ids"]),
        *[f"  - cause {cause} : {v['nombre']}" for cause, v in f["non_jugees"]["causes"].items()],
        "",
        "### Fidélité (indicateur de SM-3 par le juge)",
        "",
        f"- Affirmations de cours soutenues par l'Extrait : {formater(f['soutenues_par_extrait'], 'affirmation')} (cible 90 %)",
        f"- Soutenues par le passage entier mais pas par l'Extrait : {formater(f['soutenues_par_passage_seulement'], 'affirmation')}" + _ids(f["soutenues_par_passage_seulement"]["ids"]),
        f"- Affirmations contradictoires : {f['contradictoires']['nombre']}" + _ids(f["contradictoires"]["ids"]),
        f"- Fidélité par réponse (moyenne) : {formater_moyenne(moy['moyenne'])} ; par décision : "
        + (", ".join(f"{d} {formater_moyenne(v)}" for d, v in moy["par_decision"].items()) or "aucune"),
        "- Fidélité par type : " + (", ".join(f"{t} {formater_moyenne(v)}" for t, v in moy["par_type"].items()) or "aucun"),
        f"- Réponses sous le seuil de fidélité ({f['seuil_fidelite']:.0%}) : {len(f['reponses_sous_le_seuil'])}" + _ids(f["reponses_sous_le_seuil"]),
        f"- Réponses `web` ou `mixte` en contradiction avec les résultats web (partie distincte de SM-3) : {formater(f['web']['contradiction_avec_les_resultats_web'])}" + _ids(f["web"]["contradiction_avec_les_resultats_web"]["ids"]),
        "",
        "### Fiabilité du contrôle de sortie",
        "",
        f"- Faux retraits (retirée par le produit, soutenue selon le juge) : {formater(c['faux_retraits'])}" + _ids(c["faux_retraits"]["ids"]),
        f"- Retraits justifiés : {formater(c['retraits_justifies'])}" + _ids(c["retraits_justifies"]["ids"]),
        f"- Fausses validations (laissée passer, non soutenue selon le juge ; cas grave pour NFR-1) : {formater(c['fausses_validations'])}" + _ids(c["fausses_validations"]["ids"]),
        f"- Vraies validations : {formater(c['vraies_validations'])}",
        f"- Seuil des fausses validations : fixé par la story 7.9 ; retraits d'un autre contrôle, non croisés : {c['autres_retraits_non_croises']['nombre']}",
        "",
        "### Hallucinations",
        "",
        f"- Questions pièges et sans réponse : {h['questions_pieges_et_sans_reponse']['questions']}",
        *[
            f"  - décision {d} : {formater(v)}" + _ids(v["ids"])
            for d, v in h["questions_pieges_et_sans_reponse"]["par_decision"].items()
        ],
        f"- Aveux `AUCUNE_SOURCE_FIABLE` (sans hallucination) : {h['aveux_sans_source_fiable']['nombre']}" + _ids(h["aveux_sans_source_fiable"]["ids"]),
        *[f"- Toutes les questions, décision {d} : {formater(v)}" for d, v in h["toutes_les_questions"]["par_decision"].items()],
    ]
    return sortie
