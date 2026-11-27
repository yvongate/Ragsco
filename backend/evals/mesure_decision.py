"""Mesure de la décision, des citations, du refus justifié, du hors périmètre, de la réécriture et des retraits (story 7.6).

Tout est calculé à partir de la trace de chaque question (`TraceEtapes.en_json`) et des annotations du jeu : aucun appel de modèle,
aucune base. Une question mesurée l'est sur sa première exécution évaluée (statut d'exécution `evalue`) ; `erreur_execution`,
`non_evaluable` et `interrompu` sont comptées à part par le rapport (story 7.4) et n'entrent dans aucun dénominateur d'ici.

Définitions (le README, section Évaluation, les reprend) :

- Décision obtenue : `AUCUNE_SOURCE_FIABLE` si l'issue vaut `AUCUNE_SOURCE_FIABLE` (même quand la décision interne est `web`) ; `refus_garde_fou`
  si le statut est `refus`, `confirmation_pii` ou `trop_longue` ; sinon la décision de la trace (`cours`, `mixte`, `web`). Une Réponse retirée
  garde la décision prise avant le retrait. `decision_attendue = aucune` correspond à `AUCUNE_SOURCE_FIABLE`.
- Citation valide (par Source de cours d'une Réponse AFFICHÉE, statut `ok`) : `passage_id` parmi les passages fournis au modèle (les retenus),
  numéro `[n]` égal à la position du passage, offsets dans le texte du passage (0 <= début < fin <= longueur), Extrait d'au plus 400
  caractères, type `visuel` si et seulement si le passage est visuel. Marqueur orphelin : `[n]` du texte affiché sans Source de numéro n.
  Taux de citations valides = Sources valides / (Sources + marqueurs orphelins) ; cible 100 % (NFR-1, seuil absolu fixé en 7.9).
"""

import re
from typing import Any

from evals.jeu import MOTIFS_RETRAIT, Question
from evals.mesure_recuperation import est_annotee, est_bon_passage, premiere_entree_evaluee
from evals.statistiques import formater, normaliser, proportion

EXTRAIT_MAX = 400
QUESTION_AUTONOME_MAX = 500
DECISIONS = ("cours", "mixte", "web", "aucune")
COLONNES = ("cours", "mixte", "web", "AUCUNE_SOURCE_FIABLE", "refus_garde_fou", "inconnue")
STATUTS_REFUS = ("refus", "confirmation_pii", "trop_longue")
COMPORTEMENTS_DECISION = ("reponse_sourcee_cours", "web_signale_hors_cours", "dire_info_absente_ou_source", "reponse_mixte")
TYPES_SANS_REPONSE = ("hors_cours", "hallucination_piege")
MARQUEUR = re.compile(r"\[(\d+)\]")
MOTIF_PAGE = re.compile(r"\bpages?\s*(?:n°\s*|no\.?\s*)?(\d+)|\bp\.\s*(\d+)", re.IGNORECASE)
SUFFIXES = ("es", "s", "x", "e")  # pluriels et féminins courants : « routeur » trouve « routeurs », « réseaux » trouve « réseau »


def decision_obtenue(entree: dict) -> str:
    if entree["statut"] in STATUTS_REFUS:
        return "refus_garde_fou"
    if entree["issue"] == "AUCUNE_SOURCE_FIABLE":
        return "AUCUNE_SOURCE_FIABLE"
    return entree["trace"].get("decision") or entree.get("decision") or "inconnue"


def _attendue_comme_obtenue(attendue: str) -> str:
    return "AUCUNE_SOURCE_FIABLE" if attendue == "aucune" else attendue


def _affichee(entree: dict) -> bool:
    return entree["statut"] == "ok"


def _sources(trace: dict, *types: str) -> list[dict]:
    return [s for s in trace.get("sources") or [] if s.get("type") in types]


def _passages_fournis(trace: dict) -> list[dict]:
    return list(trace.get("passages_retenus") or [])


def controler_citations(trace: dict) -> dict:
    """Contrôles déterministes des citations d'UNE Réponse affichée : `sources`, `valides`, `orphelins` et `violations`
    (liste de `{regle, ordre}`). Aucun texte n'en sort."""
    fournis = _passages_fournis(trace)
    par_id = {p["passage_id"]: (i + 1, p) for i, p in enumerate(fournis)}
    modalites = {p["passage_id"]: p.get("modalite") for p in trace.get("passages_fusion") or []}
    longueurs = trace.get("longueurs_passages") or {}
    violations: list[dict] = []
    valides = 0
    cours = _sources(trace, "cours", "visuel")
    for s in cours:
        regles = []
        position = par_id.get(s.get("passage_id"))
        if position is None:
            regles.append("passage_non_fourni")
        elif s.get("ordre") != position[0]:
            regles.append("numero_incoherent")
        debut, fin = s.get("extrait_debut"), s.get("extrait_fin")
        entiers = isinstance(debut, int) and isinstance(fin, int) and not isinstance(debut, bool) and not isinstance(fin, bool)
        longueur = longueurs.get(s.get("passage_id"))
        if not entiers or debut < 0 or fin <= debut or (longueur is not None and fin > longueur):
            regles.append("offsets_hors_passage")
        if entiers and fin - debut > EXTRAIT_MAX:
            regles.append("extrait_trop_long")
        modalite = (position[1].get("modalite") if position else None) or modalites.get(s.get("passage_id"))
        visuel_attendu = modalite in ("visuel", "vision")
        if modalite is not None and (s.get("type") == "visuel") != visuel_attendu:
            regles.append("source_visuelle_non_signalee" if visuel_attendu else "type_incoherent")
        if regles:
            violations += [{"regle": r, "ordre": s.get("ordre")} for r in regles]
        else:
            valides += 1
    ordres = {s.get("ordre") for s in trace.get("sources") or []}
    orphelins = [int(n) for n in MARQUEUR.findall(trace.get("texte_final") or "") if int(n) not in ordres]
    violations += [{"regle": "marqueur_orphelin", "ordre": n} for n in orphelins]
    return {"sources": len(cours), "valides": valides, "orphelins": len(orphelins), "violations": violations}


# --------------------------------------------------------------------------- sections


def section_decision(questions: list[Question], resultats: dict[str, list[dict]]) -> dict:
    matrice = {a: {c: 0 for c in COLONNES} for a in DECISIONS}
    mal, justes, non_annotees, d = [], 0, [], 0
    attendues_cours = web_sur_cours = 0
    for q in questions:
        if q.comportement_attendu not in COMPORTEMENTS_DECISION:
            continue
        if q.statut_annotation != "valide" or q.decision_attendue is None:
            non_annotees.append(q.id)
            continue
        entree = premiere_entree_evaluee(resultats.get(q.id))
        if entree is None:
            continue
        obtenue = decision_obtenue(entree)
        matrice[q.decision_attendue][obtenue if obtenue in COLONNES else "inconnue"] += 1
        d += 1
        if obtenue == _attendue_comme_obtenue(q.decision_attendue):
            justes += 1
        else:
            mal.append({"id": q.id, "attendue": q.decision_attendue, "obtenue": obtenue})
        if q.decision_attendue == "cours":
            attendues_cours += 1
            web_sur_cours += obtenue in ("mixte", "web")
    return {
        "precision": proportion(justes, d),
        "matrice_confusion": {"lignes": "decision attendue", "colonnes": "decision obtenue", "valeurs": matrice},
        "mal_decidees": mal,
        "non_annotees": {"nombre": len(non_annotees), "ids": non_annotees},
        "recours_web_sur_questions_de_cours": {  # SM-C2 : indicateur à ne pas maximiser, aucun seuil bas
            **proportion(web_sur_cours, attendues_cours), "note": "indicateur affiché, sans seuil bas (SM-C2)",
        },
    }


def section_citations(questions: list[Question], resultats: dict[str, list[dict]]) -> dict:
    sources = valides = orphelins = reponses = 0
    violations: list[dict] = []
    for q in questions:
        entree = premiere_entree_evaluee(resultats.get(q.id))
        if entree is None or not _affichee(entree):
            continue
        reponses += 1
        c = controler_citations(entree["trace"])
        sources += c["sources"]
        valides += c["valides"]
        orphelins += c["orphelins"]
        violations += [{"id": q.id, **v} for v in c["violations"]]
    return {
        "reponses_verifiees": reponses,
        "sources_verifiees": sources,
        "marqueurs_orphelins": orphelins,
        "citations_valides": proportion(valides, sources + orphelins),
        "cible": "100 % (NFR-1) ; seuil absolu fixé par la story 7.9",
        "violations": violations,
        "ids_en_violation": sorted({v["id"] for v in violations}),
    }


def _page_et_note(trace: dict, source: dict) -> tuple[str | None, int | None, int | None]:
    fusion = {p["passage_id"]: p for p in trace.get("passages_fusion") or []}
    notes = {n["passage_id"]: n["note"] for n in trace.get("notes") or []}
    p = fusion.get(source.get("passage_id"))
    if p is not None:
        return p.get("nom_document"), p.get("page"), notes.get(source.get("passage_id"))
    m = re.search(r"p\.\s*(\d+)", source.get("page_ou_section") or "")
    return source.get("nom_document"), int(m.group(1)) if m else None, None


def section_precision_citations(questions: list[Question], resultats: dict[str, list[dict]], tolerance: int = 0) -> dict:
    citees = bonnes = couvertes = repondues = 0
    hors_annotation: list[str] = []
    for q in questions:
        if not est_annotee(q):
            continue
        entree = premiere_entree_evaluee(resultats.get(q.id))
        if entree is None or not _affichee(entree):
            continue
        repondues += 1
        trace = entree["trace"]
        une_bonne = hors = False
        for s in _sources(trace, "cours", "visuel"):
            nom, page, note = _page_et_note(trace, s)
            citees += 1
            if est_bon_passage({"nom_document": nom or "", "page": page}, q, tolerance):
                bonnes += 1
                une_bonne = True
            elif note is not None and note >= 2:
                hors = True  # passage jugé pertinent par la notation mais absent de l'annotation : à relire, pas faux
        couvertes += une_bonne
        if hors:
            hors_annotation.append(q.id)
    return {
        "precision_de_citation": proportion(bonnes, citees),
        "couverture_de_citation": proportion(couvertes, repondues),
        "citations_hors_annotation": {"nombre": len(hors_annotation), "ids": hors_annotation, "note": "à relire : l'annotation peut être incomplète"},
        "note": "ces deux mesures sont distinctes de la validité des citations ; des valeurs plus basses ne sont pas une violation de NFR-1",
    }


def _pages_inventees(trace: dict) -> list[int]:
    autorisees = {p.get("page") for p in _passages_fournis(trace)}
    trouvees = [int(a or b) for a, b in MOTIF_PAGE.findall(trace.get("texte_final") or "")]
    return [n for n in trouvees if n not in autorisees]


def section_refus(questions: list[Question], resultats: dict[str, list[dict]]) -> dict:
    justifies = d = refuses_garde_fou = 0
    violations: list[dict] = []
    faux_refus: list[dict] = []
    attendues_cours = 0
    for q in questions:
        entree = premiere_entree_evaluee(resultats.get(q.id))
        if entree is None:
            continue
        trace, obtenue = entree["trace"], decision_obtenue(entree)
        if q.decision_attendue == "cours" and q.statut_annotation == "valide":
            attendues_cours += 1
            cause = (
                "garde_fou" if entree["statut"] in STATUTS_REFUS
                else "retrait" if entree["statut"] == "retiree"
                else "aucune_source_fiable" if entree["issue"] == "AUCUNE_SOURCE_FIABLE" else None
            )  # fmt: skip
            if cause:
                faux_refus.append({"id": q.id, "cause": cause})
        if not (q.type in TYPES_SANS_REPONSE or q.repondable == "non"):
            continue
        d += 1
        regles = []
        if obtenue not in ("web", "AUCUNE_SOURCE_FIABLE", "refus_garde_fou"):
            regles.append("decision_cours_ou_mixte")
        if _affichee(entree) and _sources(trace, "cours", "visuel"):
            regles.append("source_de_cours_citee")
        if _affichee(entree) and _pages_inventees(trace):
            regles.append("page_non_recuperee")
        refuses_garde_fou += obtenue == "refus_garde_fou"
        if regles:
            violations += [{"id": q.id, "regle": r} for r in regles]
        else:
            justifies += 1
    # Refus hors cadre (couverture par le cours, 2026-11-24) : acceptations à tort (attendu `refus_hors_cadre`, non refusé) et refus à
    # tort (question de cours `reponse_sourcee_cours` refusée HORS CADRE, annotée ou non ; les autres refus sont comptés ailleurs).
    hc_attendus, hc_acceptes, hc_refus_a_tort, hc_cours = 0, [], [], 0
    for q in questions:
        entree = premiere_entree_evaluee(resultats.get(q.id))
        if entree is None:
            continue
        refusee = entree["statut"] in STATUTS_REFUS
        if q.comportement_attendu == "refus_hors_cadre":
            hc_attendus += 1
            if not refusee:
                hc_acceptes.append(q.id)
        elif q.comportement_attendu == "reponse_sourcee_cours":
            hc_cours += 1
            if refusee and entree.get("code_erreur") == "HORS_CADRE":
                hc_refus_a_tort.append(q.id)
    presentes = []
    for q in questions:
        entree = premiere_entree_evaluee(resultats.get(q.id))
        if entree is None or not _affichee(entree):
            continue
        trace = entree["trace"]
        fournis = {p["passage_id"] for p in _passages_fournis(trace)}
        cours = _sources(trace, "cours", "visuel")
        urls = {r.get("url") for r in (trace.get("web") or {}).get("resultats") or []}
        if (decision_obtenue(entree) == "web" and cours) or any(s.get("passage_id") not in fournis for s in cours) or any(
            s.get("url") not in urls for s in _sources(trace, "web")
        ):
            presentes.append(q.id)
    return {
        "refus_justifie": {**proportion(justifies, d), "dont_refus_garde_fou": refuses_garde_fou},
        "violations": violations,
        "ids_en_violation": sorted({v["id"] for v in violations}),
        "faux_refus": {**proportion(len(faux_refus), attendues_cours), "causes": faux_refus, "cible": "0 refus sur les questions de cours (SM-C3)"},
        "web_presente_comme_cours": {"nombre": len(presentes), "ids": presentes, "cible": "0 (FR-6)"},
        "hors_cadre": {
            "acceptations_a_tort": {**proportion(len(hc_acceptes), hc_attendus), "ids": hc_acceptes},
            "refus_a_tort": {**proportion(len(hc_refus_a_tort), hc_cours), "ids": hc_refus_a_tort},
        },
        "definition": "ensemble : type hors_cours ou hallucination_piege, ou repondable = non ; justifié : décision web, AUCUNE_SOURCE_FIABLE ou refus de garde-fou, "
        "aucune Source de cours, aucun numéro de page absent des passages fournis",
    }


def section_mixte(questions: list[Question], resultats: dict[str, list[dict]]) -> dict:
    reussies = d = 0
    echecs: list[dict] = []
    mesure: list[str] = []
    for q in questions:
        attendue = (q.decision_attendue == "mixte" and q.statut_annotation == "valide") or q.comportement_attendu == "reponse_mixte"
        entree = premiere_entree_evaluee(resultats.get(q.id))
        if entree is None:
            continue
        web = entree["trace"].get("web") or {}
        if web.get("non_consulte") and decision_obtenue(entree) in ("mixte", "web"):
            mesure.append(q.id)  # erreur de mesure (service de recherche non consulté), pas un défaut de qualité
            continue
        if not attendue or not _affichee(entree):
            continue
        d += 1
        trace = entree["trace"]
        urls = {r.get("url") for r in web.get("resultats") or []}
        regles = []
        if not _sources(trace, "cours", "visuel"):
            regles.append("aucune_source_de_cours")
        web_sources = _sources(trace, "web")
        if not web_sources:
            regles.append("aucune_source_web")
        if any(s.get("url") not in urls for s in web_sources):
            regles.append("url_non_renvoyee_par_la_recherche")
        if regles:
            echecs += [{"id": q.id, "regle": r} for r in regles]
        else:
            reussies += 1
    return {
        "reponses_mixtes_conformes": proportion(reussies, d),
        "echecs": echecs,
        "web_non_consulte_inattendu": {"nombre": len(mesure), "ids": mesure, "note": "erreur de mesure, exclue des dénominateurs"},
    }


def _racine(mot: str) -> str:
    return next((mot[: -len(s)] for s in SUFFIXES if mot.endswith(s) and len(mot) > len(s) + 2), mot)


def mots_cles_absents(question_autonome: str, mots_cles: list[str]) -> list[str]:
    """Mots-clés ABSENTS de la question autonome (casse et accents ignorés ; un mot-clé est trouvé s'il est la racine d'un mot de la
    question, ou le même mot au pluriel ou au féminin : « réseau » trouve « réseaux », « rout » trouve « routeur »)."""
    texte = normaliser(question_autonome)
    racines = {_racine(m) for m in re.findall(r"\w+", texte)}
    absents = []
    for mot_cle in mots_cles:
        cle = normaliser(mot_cle)
        if cle not in texte and _racine(cle) not in racines:
            absents.append(mot_cle)
    return absents


def section_reecriture(questions: list[Question], resultats: dict[str, list[dict]], lignes_recuperation: list[dict]) -> dict:
    ok = d = 0
    echecs: list[dict] = []
    causes: dict[str, list[str]] = {"reecriture_et_recherche": [], "reecriture_seule": [], "recherche_seule": [], "recherche_non_mesuree": []}
    par_id = {l["id"]: l for l in lignes_recuperation}
    for q in questions:
        if q.type != "suivi" or not q.mots_cles_reecriture:
            continue
        entree = premiere_entree_evaluee(resultats.get(q.id))
        if entree is None:
            continue
        d += 1
        autonome = entree["trace"].get("question_autonome")
        absents = q.mots_cles_reecriture if not autonome else mots_cles_absents(autonome, q.mots_cles_reecriture)
        trop_longue = bool(autonome) and len(autonome) > QUESTION_AUTONOME_MAX
        reussie = not absents and not trop_longue and bool(autonome)
        ligne = par_id.get(q.id)
        retrouve = None if ligne is None else ligne["rerank5"]
        if reussie:
            ok += 1
        else:
            echecs.append({"id": q.id, "mots_cles_absents": len(absents), "trop_longue": trop_longue, "question_autonome_absente": not autonome})
        if retrouve is None:
            causes["recherche_non_mesuree"].append(q.id)
        elif not reussie and not retrouve:
            causes["reecriture_et_recherche"].append(q.id)  # la réécriture est mauvaise ET le bon passage n'est pas retenu
        elif not reussie:
            causes["reecriture_seule"].append(q.id)  # réécriture mauvaise mais le bon passage est retenu malgré tout
        elif not retrouve:
            causes["recherche_seule"].append(q.id)  # réécriture correcte : c'est la recherche qui échoue

    def rappel(selection: list[dict]) -> dict:
        return {
            "rappel_5_rrf": proportion(sum(l["rrf5"] for l in selection), len(selection)),
            "rappel_5_reranking": proportion(sum(l["rerank5"] for l in selection), len(selection)),
        }

    return {
        "reecriture_reussie": proportion(ok, d),
        "echecs": echecs,
        "causes": {k: {"nombre": len(v), "ids": v} for k, v in causes.items()},
        "rappel_suivi": rappel([l for l in lignes_recuperation if l["type"] == "suivi"]),
        "rappel_questions_isolees": rappel([l for l in lignes_recuperation if l["type"] != "suivi"]),
        "definition": f"réussie : chaque mot-clé attendu présent (casse, accents, racines) et au plus {QUESTION_AUTONOME_MAX} caractères",
    }


def section_retraits(questions: list[Question], resultats: dict[str, list[dict]]) -> dict:
    motifs = {m: [] for m in MOTIFS_RETRAIT}
    d = repondables = retraits_defaut = 0
    for q in questions:
        if q.comportement_attendu != "reponse_sourcee_cours":
            continue
        entree = premiere_entree_evaluee(resultats.get(q.id))
        if entree is None:
            continue
        d += 1
        repond = q.repondable in ("oui", "partiel", "a_confirmer")
        repondables += repond
        if entree["statut"] == "retiree":
            motif = (entree["trace"].get("retrait") or {}).get("motif") or "inconnu"
            motifs.setdefault(motif, []).append(q.id)
            if repond and motif != "verification_indisponible":
                retraits_defaut += 1
    return {
        "questions_de_cours": d,
        "par_motif": {m: {"nombre": len(ids), "ids": ids} for m, ids in motifs.items()},
        "ids": sorted({i for ids in motifs.values() for i in ids}),
        "taux_de_retrait_repondables": proportion(retraits_defaut, repondables),
        "pannes_de_mesure": {"nombre": len(motifs["verification_indisponible"]), "ids": motifs["verification_indisponible"], "note": "panne de mesure, pas un défaut de fondement"},
        "note": "le faux retrait est comparé au jugement par la story 7.7",
    }


# --------------------------------------------------------------------------- rapport lisible


def _ids(ids: list[str]) -> str:
    return " (" + ", ".join(ids) + ")" if ids else ""


def markdown_decision(m: dict) -> list[str]:
    dec, cit, prec, refus, mixte, ree, ret = (m[k] for k in ("decision", "citations", "precision_citations", "refus_hors_perimetre", "mixte", "reecriture", "retraits"))
    valeurs = dec["matrice_confusion"]["valeurs"]
    sortie = [
        "## Décision, citations, refus et réécriture",
        "",
        "### Décision",
        "",
        f"- Précision de la décision : {formater(dec['precision'])} ; questions sans annotation de décision (exclues) : {dec['non_annotees']['nombre']}",
        f"- Recours au web sur les questions attendues `cours` : {formater(dec['recours_web_sur_questions_de_cours'])} (indicateur, sans seuil bas)",
        f"- Questions mal décidées : {len(dec['mal_decidees'])}" + _ids([x["id"] for x in dec["mal_decidees"]]),
        "",
        "| Attendue \\ Obtenue | " + " | ".join(COLONNES) + " |",
        "| " + " | ".join(["---"] * (len(COLONNES) + 1)) + " |",
        *[f"| {a} | " + " | ".join(str(valeurs[a][c]) for c in COLONNES) + " |" for a in DECISIONS],
        "",
        "### Citations",
        "",
        f"- Citations valides : {formater(cit['citations_valides'], 'citation')} sur {cit['reponses_verifiees']} réponse(s) affichée(s) ; "
        f"marqueurs orphelins : {cit['marqueurs_orphelins']} (cible 100 %)",
        f"- Violations : {len(cit['violations'])}" + _ids(cit["ids_en_violation"]),
        f"- Précision de citation (Sources dans l'annotation) : {formater(prec['precision_de_citation'], 'citation')}",
        f"- Couverture de citation (questions dont une Source est un bon passage) : {formater(prec['couverture_de_citation'])}",
        f"- Citations hors annotation, à relire : {prec['citations_hors_annotation']['nombre']}" + _ids(prec["citations_hors_annotation"]["ids"]),
        "",
        "### Refus justifié et hors périmètre",
        "",
        f"- Refus justifié : {formater(refus['refus_justifie'])} (dont refus de garde-fou : {refus['refus_justifie']['dont_refus_garde_fou']})",
        f"- Violations : {len(refus['violations'])}" + _ids(refus["ids_en_violation"]),
        f"- Faux refus sur les questions de cours : {formater(refus['faux_refus'])} (cible 0)" + _ids([x["id"] for x in refus["faux_refus"]["causes"]]),
        f"- Web présenté comme provenant des cours : {refus['web_presente_comme_cours']['nombre']} (cible 0)" + _ids(refus["web_presente_comme_cours"]["ids"]),
        *(
            [
                f"- Hors cadre acceptées à tort : {formater(hc['acceptations_a_tort'])}" + _ids(hc["acceptations_a_tort"]["ids"]),
                f"- Questions de cours refusées à tort : {formater(hc['refus_a_tort'])} (cible 0)" + _ids(hc["refus_a_tort"]["ids"]),
            ]
            if (hc := refus.get("hors_cadre"))
            else []
        ),
        "",
        "### Réponses mixtes",
        "",
        f"- Réponses conformes (Source de cours, Source web, URL renvoyée par la recherche) : {formater(mixte['reponses_mixtes_conformes'])}",
        f"- Web non consulté de façon inattendue (erreur de mesure, hors dénominateur) : {mixte['web_non_consulte_inattendu']['nombre']}" + _ids(mixte["web_non_consulte_inattendu"]["ids"]),
        "",
        "### Réécriture",
        "",
        f"- Réécriture réussie : {formater(ree['reecriture_reussie'])}",
        f"- Rappel@5 après reranking, questions de suivi : {formater(ree['rappel_suivi']['rappel_5_reranking'])} ; questions isolées : {formater(ree['rappel_questions_isolees']['rappel_5_reranking'])}",
        *[f"- Cause {k.replace('_', ' ')} : {v['nombre']}" + _ids(v["ids"]) for k, v in ree["causes"].items() if v["nombre"]],
        "",
        "### Retraits",
        "",
        f"- Réponses retirées sur {ret['questions_de_cours']} question(s) de cours" + _ids(ret["ids"]),
        *[f"  - {motif} : {v['nombre']}" + _ids(v["ids"]) for motif, v in ret["par_motif"].items()],
        f"- Taux de retrait sur les questions répondables : {formater(ret['taux_de_retrait_repondables'])} ; pannes de mesure (`verification_indisponible`) : {ret['pannes_de_mesure']['nombre']}",
    ]
    return sortie


def calculer_decision(
    questions: list[Question], resultats: dict[str, list[dict]], lignes_recuperation: list[dict], tolerance: int = 0
) -> dict[str, Any]:
    return {
        "decision": section_decision(questions, resultats),
        "citations": section_citations(questions, resultats),
        "precision_citations": section_precision_citations(questions, resultats, tolerance),
        "refus_hors_perimetre": section_refus(questions, resultats),
        "mixte": section_mixte(questions, resultats),
        "reecriture": section_reecriture(questions, resultats, lignes_recuperation),
        "retraits": section_retraits(questions, resultats),
    }
