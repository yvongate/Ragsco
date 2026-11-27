"""Mesure de la récupération et du reranking (story 7.5), calculée UNIQUEMENT à partir de la trace de chaque question et des annotations
du jeu : aucun appel de modèle, aucun accès à la base (les passages viennent du `Retriever` réel via le rejeu de la story 7.3, donc avec
son filtre : quarantaine, suppression en cours, indexation en cours, ancienne tentative).

Définitions (le README, section Évaluation, les reprend) :

- Questions mesurées : `statut_annotation = valide`, `repondable` à `oui` ou `partiel`, `document_attendu` ET `pages_attendues` renseignés,
  exécution `evalue` ET recherche effectuée (statut autre que `refus`, `confirmation_pii`, `trop_longue`). Les autres sont comptées à part
  (`exclusions`) et exclues de tous les dénominateurs ; une panne de recherche (`RECHERCHE_INDISPONIBLE`) n'est JAMAIS un rappel de 0 %.
- Bon passage : `nom_document` dans `document_attendu` (casse, accents et espaces ignorés) ET `page` dans `pages_attendues` à
  `tolerance_pages` près (0 par défaut : égalité exacte).
- Rang : position (à partir de 1) du premier bon passage dans la liste des 20 passages de la fusion RRF, et dans la liste des 5 passages
  retenus après notation (ordre de la trace : note décroissante, ex æquo départagés par l'ordre RRF, comme le pipeline).
- rappel@k : questions ayant au moins un bon passage dans les k premiers / questions mesurées (taux de réussite par question ; k plus grand
  que la liste : toute la liste). MRR : moyenne de 1 / rang, 0 si aucun bon passage dans la liste.
"""

from typing import Any

from evals.jeu import Question
from evals.statistiques import formater, formater_moyenne, moyenne, normaliser, proportion

K_RRF = 20
K_RERANKING = 5
STATUTS_SANS_RECHERCHE = ("refus", "confirmation_pii", "trop_longue")
MODALITES_VISUELLES = ("visuel", "vision")  # le port `Retriever` écrit `visuel` (l'epic parle de `vision`) : les deux sont acceptées
SANS_MATIERE = "(sans matière)"
RAPPEL_DECISION_VISUEL = (
    "Cet écart est le critère d'une éventuelle branche visuelle ColPali (AD-9, AR-76) : la décision revient à l'utilisateur, elle n'est pas automatique."
)


def est_annotee(q: Question) -> bool:
    """Question mesurable pour la récupération (voir l'en-tête du module)."""
    return bool(q.statut_annotation == "valide" and q.repondable in ("oui", "partiel") and q.document_attendu and q.pages_attendues)


def est_bon_passage(passage: dict, q: Question, tolerance: int = 0) -> bool:
    documents = {normaliser(d) for d in (q.document_attendu or [])}
    if normaliser(passage.get("nom_document", "")) not in documents:
        return False
    page = passage.get("page")
    return isinstance(page, int) and any(abs(page - attendue) <= tolerance for attendue in (q.pages_attendues or []))


def premiere_entree_evaluee(entrees: list[dict] | None) -> dict | None:
    """Plusieurs répétitions : la première exécution évaluée représente la question (la stabilité est mesurée à part)."""
    return next((e for e in entrees or [] if e["statut_execution"] == "evalue"), None)


def evaluer_question(q: Question, trace: dict, tolerance: int = 0) -> dict:
    """Une ligne de mesure : rangs, présences et indicateurs de reranking de UNE question (aucune agrégation)."""
    fusion = list(trace.get("passages_fusion") or [])[:K_RRF]
    retenus = list(trace.get("passages_retenus") or [])[:K_RERANKING]
    bons = [est_bon_passage(p, q, tolerance) for p in fusion]
    bons_retenus = [est_bon_passage(p, q, tolerance) for p in retenus]
    rang_rrf = next((i + 1 for i, b in enumerate(bons) if b), None)
    rang_rerank = next((i + 1 for i, b in enumerate(bons_retenus) if b), None)
    notes = {n["passage_id"]: n["note"] for n in trace.get("notes") or []}
    notes_bons = [notes[p["passage_id"]] for p, b in zip(fusion, bons) if b and p["passage_id"] in notes]
    visuel = lambda p: p.get("modalite") in MODALITES_VISUELLES  # noqa: E731
    present = rang_rrf is not None
    rrf5 = rang_rrf is not None and rang_rrf <= K_RERANKING
    rerank5 = rang_rerank is not None

    def modalite(liste, drapeaux, k, voulue_visuelle: bool) -> bool:
        return any(b and visuel(p) == voulue_visuelle for p, b in list(zip(liste, drapeaux))[:k])

    return {
        "id": q.id, "type": q.type, "matiere": q.matiere or SANS_MATIERE, "besoin_visuel": q.besoin_visuel is True,
        "rang_rrf": rang_rrf, "rang_reranking": rang_rerank,
        "rrf5": rrf5, "rrf20": present, "rerank5": rerank5,
        "rr_rrf": 1 / rang_rrf if rang_rrf else 0.0, "rr_reranking": 1 / rang_rerank if rang_rerank else 0.0,
        "gain": (not rrf5) and rerank5,  # absent des 5 premiers de la fusion, présent dans les 5 retenus
        "perte": present and not rerank5,  # présent dans les 20, absent des 5 retenus (écarté par le reranking)
        "perte_rappel5": rrf5 and not rerank5,  # était dans les 5 premiers de la fusion, n'est plus dans les 5 retenus
        "bons_dans_20": sum(bons),
        "bons_notes_2_ou_3": sum(1 for n in notes_bons if n >= 2),
        "bons_avec_note": len(notes_bons),
        "aucune_note_positive": present and bool(notes) and max(notes.values()) == 0,
        "modalite": {
            "rrf5_visuel": modalite(fusion, bons, K_RERANKING, True), "rrf5_texte": modalite(fusion, bons, K_RERANKING, False),
            "rrf20_visuel": modalite(fusion, bons, K_RRF, True), "rrf20_texte": modalite(fusion, bons, K_RRF, False),
            "rerank5_visuel": modalite(retenus, bons_retenus, K_RERANKING, True), "rerank5_texte": modalite(retenus, bons_retenus, K_RERANKING, False),
        },
    }  # fmt: skip


def lignes_et_exclusions(
    questions: list[Question], resultats: dict[str, list[dict]], tolerance: int = 0
) -> tuple[list[dict], dict]:
    """Lignes de mesure des questions mesurables et décompte des exclusions (identifiants seulement)."""
    lignes: list[dict] = []
    non_annotees, non_evaluees, sans_recherche, indisponibles, hors_perimetre = [], [], [], [], 0
    for q in questions:
        if any(e.get("code_erreur") == "RECHERCHE_INDISPONIBLE" for e in resultats.get(q.id) or []):
            indisponibles.append(q.id)  # toute question, annotée ou non : la base est indisponible, la mesure n'est pas valable
        if not est_annotee(q):
            if q.repondable in ("oui", "partiel"):
                non_annotees.append(q.id)
            else:
                hors_perimetre += 1
            continue
        entrees = resultats.get(q.id)
        entree = premiere_entree_evaluee(entrees)
        if entree is None:
            non_evaluees.append(q.id)
            continue
        if entree["statut"] in STATUTS_SANS_RECHERCHE:
            sans_recherche.append(q.id)
            continue
        lignes.append(evaluer_question(q, entree["trace"], tolerance))
    exclusions = {
        "non_annotees": {"nombre": len(non_annotees), "ids": non_annotees},
        "hors_perimetre_repondable": hors_perimetre,  # `repondable` ni `oui` ni `partiel` : jamais mesuré par la récupération
        "non_evaluees": {"nombre": len(non_evaluees), "ids": non_evaluees},  # erreur d'exécution, non évaluable, non rejouée
        "sans_recherche": {"nombre": len(sans_recherche), "ids": sans_recherche},  # refus ou confirmation avant la recherche
    }
    return lignes, {**exclusions, "recherche_indisponible": indisponibles}


def _agreger(lignes: list[dict]) -> dict:
    d = len(lignes)
    return {
        "questions": d,
        "rappel_5_rrf": proportion(sum(l["rrf5"] for l in lignes), d),
        "rappel_20_rrf": proportion(sum(l["rrf20"] for l in lignes), d),
        "rappel_5_reranking": proportion(sum(l["rerank5"] for l in lignes), d),
        "mrr_rrf": moyenne([l["rr_rrf"] for l in lignes]),
        "mrr_reranking": moyenne([l["rr_reranking"] for l in lignes]),
    }


def _par(lignes: list[dict], cle: str) -> dict:
    groupes: dict[str, list[dict]] = {}
    for l in lignes:
        groupes.setdefault(str(l[cle]), []).append(l)
    return {k: _agreger(v) for k, v in sorted(groupes.items())}


def section_reranking(lignes: list[dict]) -> dict:
    d = len(lignes)
    avec_bon = [l for l in lignes if l["rrf20"]]
    gain = sum(l["gain"] for l in lignes)
    perte_rappel5 = sum(l["perte_rappel5"] for l in lignes)
    n_rrf5, n_rerank5 = sum(l["rrf5"] for l in lignes), sum(l["rerank5"] for l in lignes)
    taux_rrf5 = n_rrf5 / d if d else None
    taux_rerank5 = n_rerank5 / d if d else None
    return {
        "questions": d,
        "gain_rappel_5": {  # rappel@5 après notation moins rappel@5 de la fusion seule (points de pourcentage)
            "points": None if d == 0 else round((taux_rerank5 - taux_rrf5) * 100, 2),
            "rappel_5_reranking": proportion(n_rerank5, d), "rappel_5_rrf": proportion(n_rrf5, d),
        },
        "gains": {"nombre": gain, "ids": [l["id"] for l in lignes if l["gain"]]},  # remontés dans les 5 retenus
        "pertes": {"nombre": sum(l["perte"] for l in lignes), "ids": [l["id"] for l in lignes if l["perte"]]},  # présents dans les 20, écartés
        "pertes_rappel_5": {"nombre": perte_rappel5, "ids": [l["id"] for l in lignes if l["perte_rappel5"]]},  # étaient dans les 5 de la fusion
        "bons_passages_notes_2_ou_3": proportion(sum(l["bons_notes_2_ou_3"] for l in lignes), sum(l["bons_avec_note"] for l in lignes)),
        "risque_decision_web_a_tort": {  # un bon passage dans les 20 mais aucune note au-dessus de 0
            **proportion(sum(l["aucune_note_positive"] for l in avec_bon), len(avec_bon)),
            "ids": [l["id"] for l in avec_bon if l["aucune_note_positive"]],
        },
    }


def section_visuel(lignes: list[dict], minimum: int) -> dict:
    avec = [l for l in lignes if l["besoin_visuel"]]
    sans = [l for l in lignes if not l["besoin_visuel"]]
    insuffisant = len(avec) < minimum
    ag_avec, ag_sans = _agreger(avec), _agreger(sans)
    metriques = ("rappel_5_rrf", "rappel_20_rrf", "rappel_5_reranking")

    def modalites(groupe: list[dict]) -> dict:
        d = len(groupe)
        return {f"{k}_{m}": proportion(sum(l["modalite"][f"{k}_{m}"] for l in groupe), d) for k in ("rrf5", "rrf20", "rerank5") for m in ("visuel", "texte")}

    ecart = None
    if not insuffisant and sans:
        ecart = {m: round((ag_avec[m]["taux"] - ag_sans[m]["taux"]) * 100, 2) for m in metriques}
    return {
        "minimum_besoin_visuel": minimum,
        "echantillon_insuffisant": insuffisant,
        "avec_besoin_visuel": {**ag_avec, "affichage": "échantillon insuffisant" if insuffisant else None, "par_modalite": modalites(avec)},
        "sans_besoin_visuel": {**ag_sans, "par_modalite": modalites(sans)},
        "ecart_points": ecart,  # avec moins sans (négatif : le contenu visuel est moins bien retrouvé)
        "rappel": RAPPEL_DECISION_VISUEL,
    }


def calculer_recuperation(questions: list[Question], resultats: dict[str, list[dict]], tolerance: int = 0, minimum_visuel: int = 6) -> tuple[dict, list[dict]]:
    """Section `recuperation` du rapport et lignes de mesure (réutilisées par la mesure de la réécriture, story 7.6)."""
    lignes, exclusions = lignes_et_exclusions(questions, resultats, tolerance)
    section = {
        "definition": {"k_rrf": K_RRF, "k_reranking": K_RERANKING, "tolerance_pages": tolerance},
        "exclusions": {k: v for k, v in exclusions.items() if k != "recherche_indisponible"},
        "recherche_indisponible": exclusions["recherche_indisponible"],
        "global": _agreger(lignes),
        "par_matiere": _par(lignes, "matiere"),
        "par_type": _par(lignes, "type"),
        "besoin_visuel": {
            "avec": _agreger([l for l in lignes if l["besoin_visuel"]]),
            "sans": _agreger([l for l in lignes if not l["besoin_visuel"]]),
        },
        "reranking": section_reranking(lignes),
        "contenu_visuel": section_visuel(lignes, minimum_visuel),
        "questions_non_retrouvees": [l["id"] for l in lignes if not l["rrf20"]],
        "questions_mesurees": [l["id"] for l in lignes],  # story 7.9 : verdicts par identifiant de la référence
        "questions_non_retrouvees_rerank5": [l["id"] for l in lignes if not l["rerank5"]],
    }
    return section, lignes


# --------------------------------------------------------------------------- rapport lisible


def _ligne(*cellules: Any) -> str:
    return "| " + " | ".join(str(c) for c in cellules) + " |"


def _tableau(groupes: dict[str, dict], titre: str) -> list[str]:
    lignes = [_ligne(titre, "Rappel@5 RRF", "Rappel@20 RRF", "Rappel@5 reranking", "MRR RRF", "MRR reranking"), _ligne(*["---"] * 6)]
    for nom, g in groupes.items():
        lignes.append(
            _ligne(nom, formater(g["rappel_5_rrf"]), formater(g["rappel_20_rrf"]), formater(g["rappel_5_reranking"]), formater_moyenne(g["mrr_rrf"]), formater_moyenne(g["mrr_reranking"]))
        )
    return lignes


def markdown_recuperation(r: dict) -> list[str]:
    ex = r["exclusions"]
    d = r["definition"]
    sortie = [
        "## Récupération et reranking",
        "",
        f"Passages : {d['k_rrf']} de la fusion RRF, {d['k_reranking']} retenus après notation ; tolérance de pages : {d['tolerance_pages']}. "
        "Seules les questions annotées et validées sont mesurées ; chaque pourcentage est donné avec son numérateur et son dénominateur "
        "(intervalle de Wilson à 95 % dans `rapport.json`).",
        "",
        f"- Questions mesurées : {r['global']['questions']}",
        f"- Questions non annotées (exclues du dénominateur) : {ex['non_annotees']['nombre']}"
        + (" (" + ", ".join(ex["non_annotees"]["ids"]) + ")" if ex["non_annotees"]["ids"] else ""),
        f"- Questions annotées non évaluées (erreur d'exécution) : {ex['non_evaluees']['nombre']} ; sans recherche (refus, confirmation) : {ex['sans_recherche']['nombre']}",
        f"- Questions hors périmètre de la récupération (`repondable` ni oui ni partiel) : {ex['hors_perimetre_repondable']}",
        "",
        *_tableau({"Ensemble": r["global"]}, "Groupe"),
        "",
        *_tableau(r["par_type"], "Type"),
        "",
        *_tableau(r["par_matiere"], "Matière"),
        "",
        *([] if r["contenu_visuel"]["echantillon_insuffisant"] else [*_tableau({"Avec besoin visuel": r["besoin_visuel"]["avec"], "Sans besoin visuel": r["besoin_visuel"]["sans"]}, "Contenu"), ""]),
        "### Reranking",
        "",
    ]
    rr = r["reranking"]
    gain = rr["gain_rappel_5"]
    sortie += [
        f"- Gain de rappel@5 (après notation moins RRF seul) : {'n/d' if gain['points'] is None else str(gain['points']).replace('.', ',') + ' points'}"
        f" ({formater(gain['rappel_5_reranking'])} contre {formater(gain['rappel_5_rrf'])})",
        f"- Questions où le reranking fait remonter un bon passage dans les 5 (gain) : {rr['gains']['nombre']}",
        f"- Questions où un bon passage présent dans les 20 est écarté (perte) : {rr['pertes']['nombre']}"
        + (" (" + ", ".join(rr["pertes"]["ids"]) + ")" if rr["pertes"]["ids"] else ""),
        f"- Dont pertes de rappel@5 (le bon passage était dans les 5 premiers de la fusion) : {rr['pertes_rappel_5']['nombre']}",
        f"- Bons passages notés 2 ou 3 : {formater(rr['bons_passages_notes_2_ou_3'], 'passage')}",
        f"- Questions sans aucune note au-dessus de 0 alors qu'un bon passage existait (risque de décision web à tort) : {formater(rr['risque_decision_web_a_tort'])}"
        + (" (" + ", ".join(rr["risque_decision_web_a_tort"]["ids"]) + ")" if rr["risque_decision_web_a_tort"]["ids"] else ""),
        "",
        "### Contenu visuel",
        "",
    ]
    v = r["contenu_visuel"]
    if v["echantillon_insuffisant"]:
        sortie.append(
            f"- Échantillon insuffisant : {v['avec_besoin_visuel']['questions']} question(s) avec besoin visuel (minimum {v['minimum_besoin_visuel']}) ; aucun pourcentage affiché."
        )
    else:
        for nom, g in (("Avec besoin visuel", v["avec_besoin_visuel"]), ("Sans besoin visuel", v["sans_besoin_visuel"])):
            sortie.append(f"- {nom} : rappel@5 RRF {formater(g['rappel_5_rrf'])} ; rappel@20 RRF {formater(g['rappel_20_rrf'])} ; rappel@5 reranking {formater(g['rappel_5_reranking'])}")
            pm = g["par_modalite"]
            sortie.append(
                f"  - par modalité (rappel@5 RRF) : passages visuels {formater(pm['rrf5_visuel'])} ; texte natif {formater(pm['rrf5_texte'])}"
            )
        e = v["ecart_points"]
        sortie.append(
            "- Écart (avec moins sans) : " + (", ".join(f"{m} {str(x).replace('.', ',')} points" for m, x in e.items()) if e else "n/d (aucune question sans besoin visuel)")
        )
    sortie += ["", v["rappel"]]
    if r["recherche_indisponible"]:
        sortie += ["", "Recherche indisponible : " + ", ".join(r["recherche_indisponible"]) + " (mesure invalide, code de sortie 2)."]
    return sortie
