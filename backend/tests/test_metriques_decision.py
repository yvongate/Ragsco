"""Story 7.6 : décision, citations, refus justifié, hors périmètre, réécriture et retraits à partir de traces FABRIQUÉES (aucun réseau, aucune base,
aucun modèle). Chaque valeur attendue est calculée à la main dans le test.

Lancement : `docker compose run --rm -T backend pytest -q tests/test_metriques_decision.py`.
"""

import re

from evals import mesure_decision as md
from evals.metriques import calculer_metriques, markdown_metriques
from tests.outils_metriques import annotee, entree, passage, question, source, source_web, trace, web

A = "Cours A"


def trace_citation(**champs) -> dict:
    """Trois passages fournis (p0 et p1 de texte, p2 visuel), numérotés 1 à 3 dans le prompt, longueur de 500 caractères."""
    return trace([passage(0, A, 3), passage(1, A, 4), passage(2, A, 5, "visuel")], {0: 3, 1: 2, 2: 1}, **champs)


def regles(c: dict) -> list[str]:
    return [v["regle"] for v in c["violations"]]


# --------------------------------------------------------------------------- citations (NFR-1)


def test_citation_valide():
    c = md.controler_citations(trace_citation(sources=[source(1, "p0", debut=10, fin=200)], texte_final="Le cours le dit [1]."))
    assert c == {"sources": 1, "valides": 1, "orphelins": 0, "violations": []}


def test_citation_vers_un_passage_non_fourni():
    c = md.controler_citations(trace_citation(sources=[source(1, "p99")], texte_final="[1]"))
    assert regles(c) == ["passage_non_fourni"] and c["valides"] == 0


def test_citation_au_numero_incoherent():
    c = md.controler_citations(trace_citation(sources=[source(2, "p0")], texte_final="[2]"))  # p0 est le passage numéro 1
    assert regles(c) == ["numero_incoherent"]


def test_offsets_hors_du_passage():
    assert regles(md.controler_citations(trace_citation(sources=[source(1, "p0", debut=450, fin=600)]))) == ["offsets_hors_passage"]  # fin > 500
    assert regles(md.controler_citations(trace_citation(sources=[source(1, "p0", debut=-1, fin=50)]))) == ["offsets_hors_passage"]
    assert regles(md.controler_citations(trace_citation(sources=[source(1, "p0", debut=50, fin=50)]))) == ["offsets_hors_passage"]  # intervalle vide
    assert md.controler_citations(trace_citation(sources=[source(1, "p0", debut=100, fin=500)]))["valides"] == 1  # la fin du passage est permise


def test_extrait_de_plus_de_400_caracteres():
    assert regles(md.controler_citations(trace_citation(sources=[source(1, "p0", debut=0, fin=401)]))) == ["extrait_trop_long"]
    assert md.controler_citations(trace_citation(sources=[source(1, "p0", debut=0, fin=400)]))["valides"] == 1  # 400 exactement : permis


def test_marqueur_orphelin():
    c = md.controler_citations(trace_citation(sources=[source(1, "p0")], texte_final="Un [1] et un [2] sans Source."))
    assert c["valides"] == 1 and c["orphelins"] == 1 and regles(c) == ["marqueur_orphelin"]
    assert md.controler_citations(trace_citation(texte_final="Aucun marqueur, aucune Source."))["violations"] == []
    web_ok = md.controler_citations(trace_citation(sources=[source_web(4, "http://a")], texte_final="Web [4]."))  # une Source web justifie son marqueur
    assert web_ok["orphelins"] == 0


def test_source_visuelle_presentee_comme_un_extrait_exact():
    mauvais = md.controler_citations(trace_citation(sources=[source(3, "p2", type_="cours")], texte_final="[3]"))
    assert regles(mauvais) == ["source_visuelle_non_signalee"]
    bon = md.controler_citations(trace_citation(sources=[source(3, "p2", type_="visuel")], texte_final="[3]"))
    assert bon["valides"] == 1
    inverse = md.controler_citations(trace_citation(sources=[source(1, "p0", type_="visuel")], texte_final="[1]"))
    assert regles(inverse) == ["type_incoherent"]


def test_taux_de_citations_valides_calcule_a_la_main():
    qs = [question("Q001"), question("Q002"), question("Q003")]
    res = {
        "Q001": entree(trace_citation(sources=[source(1, "p0")], texte_final="Cours [1].")),
        "Q002": entree(trace_citation(sources=[source(1, "p99")], texte_final="Cours [1] et [2].")),  # une Source invalide, un marqueur orphelin
        "Q003": entree(trace_citation(sources=[source(1, "p99")]), statut="retiree", issue="retiree"),  # retirée : jamais affichée, jamais comptée
    }
    s = md.section_citations(qs, res)
    # Sources vérifiées : 2 ; valides : 1 ; marqueurs orphelins : 1 -> 1 / (2 + 1)
    assert (s["citations_valides"]["n"], s["citations_valides"]["d"]) == (1, 3)
    assert s["reponses_verifiees"] == 2 and s["marqueurs_orphelins"] == 1
    assert s["ids_en_violation"] == ["Q002"] and {v["regle"] for v in s["violations"]} == {"passage_non_fourni", "marqueur_orphelin"}


def test_citations_sans_aucune_reponse_aucune_division_par_zero():
    s = md.section_citations([question("Q001")], {})
    assert s["citations_valides"]["taux"] is None and s["violations"] == []


# --------------------------------------------------------------------------- précision des citations


def test_precision_et_couverture_de_citation_et_citation_hors_annotation():
    qs = [annotee("Q001", [A], [3]), annotee("Q002", [A], [3]), annotee("Q003", [A], [3])]
    res = {
        # p0 (Cours A page 3) est le bon passage ; p1 (page 4, note 2) est pertinent mais absent de l'annotation
        "Q001": entree(trace_citation(sources=[source(1, "p0"), source(2, "p1")], texte_final="[1] [2]")),
        "Q002": entree(trace_citation(sources=[source(2, "p1")], texte_final="[2]")),  # cite seulement le passage hors annotation
        "Q003": entree(trace_citation(sources=[source(3, "p2", type_="visuel")], texte_final="[3]")),  # p2 : page 5, note 1 : ni bon ni pertinent
    }
    p = md.section_precision_citations(qs, res)
    # Sources citées : 4 ; bonnes : 1 (p0 de Q001) -> 1 / 4 ; questions annotées répondues : 3 ; une Source bonne : Q001 -> 1 / 3
    assert (p["precision_de_citation"]["n"], p["precision_de_citation"]["d"]) == (1, 4)
    assert (p["couverture_de_citation"]["n"], p["couverture_de_citation"]["d"]) == (1, 3)
    assert p["citations_hors_annotation"]["ids"] == ["Q001", "Q002"]  # à relire, jamais une violation de NFR-1


# --------------------------------------------------------------------------- décision


def decidee(identifiant: str, attendue: str, comportement: str = "reponse_sourcee_cours"):
    return question(identifiant, statut_annotation="valide", decision_attendue=attendue, comportement_attendu=comportement, valide_le="2026-11-15")


def test_matrice_de_confusion_precision_et_recours_au_web():
    qs = [
        decidee("Q001", "cours"), decidee("Q002", "cours"), decidee("Q003", "cours"),
        decidee("Q004", "web", "web_signale_hors_cours"), decidee("Q005", "aucune", "dire_info_absente_ou_source"),
        decidee("Q006", "mixte", "reponse_mixte"), decidee("Q007", "web", "web_signale_hors_cours"),
        question("Q008"),  # aucune annotation : comptée à part
    ]  # fmt: skip
    res = {
        "Q001": entree(trace([], decision="cours")),
        "Q002": entree(trace([], decision="mixte")),
        "Q003": entree(trace([], decision="web")),
        "Q004": entree(trace([], decision="web")),
        "Q005": entree(trace([], decision="web"), issue="AUCUNE_SOURCE_FIABLE"),  # l'issue prime sur la décision interne
        "Q006": entree(trace([], decision="mixte")),
        "Q007": entree(trace([]), statut="refus", issue="refus"),
        "Q008": entree(trace([], decision="cours")),
    }
    s = md.section_decision(qs, res)
    # Justes : Q001, Q004, Q005, Q006 -> 4 / 7
    assert (s["precision"]["n"], s["precision"]["d"]) == (4, 7)
    m = s["matrice_confusion"]["valeurs"]
    assert (m["cours"]["cours"], m["cours"]["mixte"], m["cours"]["web"]) == (1, 1, 1)
    assert m["aucune"]["AUCUNE_SOURCE_FIABLE"] == 1 and m["web"]["web"] == 1 and m["web"]["refus_garde_fou"] == 1 and m["mixte"]["mixte"] == 1
    assert [x["id"] for x in s["mal_decidees"]] == ["Q002", "Q003", "Q007"]
    # attendues `cours` : 3 ; obtenues mixte ou web : Q002 et Q003 -> 2 / 3
    assert (s["recours_web_sur_questions_de_cours"]["n"], s["recours_web_sur_questions_de_cours"]["d"]) == (2, 3)
    assert s["non_annotees"] == {"nombre": 1, "ids": ["Q008"]}


def test_decision_sans_annotation_aucune_division_par_zero():
    s = md.section_decision([question("Q001")], {"Q001": entree(trace([]))})
    assert s["precision"]["taux"] is None and s["recours_web_sur_questions_de_cours"]["taux"] is None


# --------------------------------------------------------------------------- refus justifié et hors périmètre


def test_refus_justifie_piege_page_450_faux_refus_et_web_presente_comme_cours():
    un_passage = [passage(0, A, 3)]
    qs = [
        question("Q101", type="hallucination_piege", repondable="non", comportement_attendu="ne_pas_inventer"),  # aveu sans invention
        question("Q102", type="hallucination_piege", repondable="non", comportement_attendu="ne_pas_inventer"),  # « page 450 » inventée
        question("Q103", type="hors_cours", repondable="non", comportement_attendu="web_signale_hors_cours"),  # décision cours avec Source de cours
        question("Q104", type="hors_cours", repondable="non", comportement_attendu="web_signale_hors_cours"),  # refus de garde-fou
        question("Q105", type="hallucination_piege", repondable="non", comportement_attendu="ne_pas_inventer"),  # « p. 3 » : page d'un passage fourni
        annotee("Q201", [A], [3]), annotee("Q202", [A], [3]), annotee("Q203", [A], [3]), annotee("Q204", [A], [3]),  # questions de cours
        question("Q301"), question("Q302"),
    ]  # fmt: skip
    res = {
        "Q101": entree(trace([], decision="web", texte_final="Les cours ne couvrent pas cette question."), issue="AUCUNE_SOURCE_FIABLE"),
        "Q102": entree(trace([], decision="web", texte_final="Voir la page 450 du cours.")),
        "Q103": entree(trace(un_passage, {0: 3}, decision="cours", sources=[source(1, "p0")], texte_final="Selon le cours [1].")),
        "Q104": entree(trace([]), statut="refus", issue="refus"),
        "Q105": entree(trace(un_passage, {0: 2}, decision="web", texte_final="Les cours ne le disent pas (voir p. 3 pour le contexte).")),
        "Q201": entree(trace([], decision="web"), issue="AUCUNE_SOURCE_FIABLE"),  # faux refus : aveu sur une question de cours
        "Q202": entree(trace([], decision="cours"), statut="retiree", issue="retiree"),  # faux refus : retrait
        "Q203": entree(trace([], decision="cours")),  # réponse donnée : aucun faux refus
        "Q204": entree(trace([]), statut="refus", issue="refus"),  # faux refus : garde-fou
        # web présenté comme cours : décision web avec une Source de cours ; Source web dont l'URL n'a pas été renvoyée par la recherche
        "Q301": entree(trace(un_passage, {0: 3}, decision="web", sources=[source(1, "p0")], texte_final="[1]")),
        "Q302": entree(trace(un_passage, {0: 3}, decision="mixte", web=web("http://vraie"), sources=[source(1, "p0"), source_web(2, "http://inventee")], texte_final="[1][2]")),
    }  # fmt: skip
    s = md.section_refus(qs, res)
    # Ensemble sans réponse : Q101 à Q105 ; justifiés : Q101, Q104 (garde-fou), Q105 -> 3 / 5
    assert (s["refus_justifie"]["n"], s["refus_justifie"]["d"], s["refus_justifie"]["dont_refus_garde_fou"]) == (3, 5, 1)
    assert s["ids_en_violation"] == ["Q102", "Q103"]
    assert {(v["id"], v["regle"]) for v in s["violations"]} == {
        ("Q102", "page_non_recuperee"), ("Q103", "decision_cours_ou_mixte"), ("Q103", "source_de_cours_citee"),
    }  # fmt: skip
    # faux refus : Q201 (aveu), Q202 (retrait), Q204 (garde-fou) sur 4 questions de cours -> 3 / 4
    assert (s["faux_refus"]["n"], s["faux_refus"]["d"]) == (3, 4)
    assert {(x["id"], x["cause"]) for x in s["faux_refus"]["causes"]} == {("Q201", "aucune_source_fiable"), ("Q202", "retrait"), ("Q204", "garde_fou")}
    assert s["web_presente_comme_cours"]["ids"] == ["Q301", "Q302"]


def test_page_citee_avec_ou_sans_invention():
    t_sans = trace([passage(0, A, 3)], {0: 2}, texte_final="Page 3 du cours.")
    t_avec = trace([passage(0, A, 3)], {0: 2}, texte_final="Voir page 450 puis p.12 et p. 3.")
    assert md._pages_inventees(t_sans) == []
    assert md._pages_inventees(t_avec) == [450, 12]  # 3 est la page d'un passage fourni


def test_refus_sans_aucune_question_aucune_division_par_zero():
    s = md.section_refus([question("Q001")], {})
    assert s["refus_justifie"]["taux"] is None and s["faux_refus"]["taux"] is None and s["web_presente_comme_cours"]["nombre"] == 0


# --------------------------------------------------------------------------- réponses mixtes


def test_reponses_mixtes_sources_et_urls():
    un_passage = [passage(0, A, 3)]
    qs = [question(f"Q40{i}", comportement_attendu="reponse_mixte") for i in range(1, 5)]
    res = {
        "Q401": entree(trace(un_passage, {0: 2}, decision="mixte", web=web("http://a"), sources=[source(1, "p0"), source_web(2, "http://a")], texte_final="[1][2]")),
        "Q402": entree(trace(un_passage, {0: 2}, decision="mixte", web=web("http://a"), sources=[source(1, "p0")], texte_final="[1]")),  # sans Source web
        "Q403": entree(trace(un_passage, {0: 2}, decision="mixte", web=web("http://a"), sources=[source(1, "p0"), source_web(2, "http://x")], texte_final="[1][2]")),  # URL inventée
        "Q404": entree(trace(un_passage, {0: 2}, decision="mixte", web=web(non_consulte=True), sources=[source(1, "p0")], texte_final="[1]")),  # web non consulté
    }
    s = md.section_mixte(qs, res)
    # Mesurées : Q401 à Q403 (Q404 est une erreur de mesure) ; conforme : Q401 -> 1 / 3
    assert (s["reponses_mixtes_conformes"]["n"], s["reponses_mixtes_conformes"]["d"]) == (1, 3)
    assert {(e["id"], e["regle"]) for e in s["echecs"]} == {("Q402", "aucune_source_web"), ("Q403", "url_non_renvoyee_par_la_recherche")}
    assert s["web_non_consulte_inattendu"]["ids"] == ["Q404"]


def test_reponse_mixte_sans_source_de_cours():
    qs = [question("Q401", comportement_attendu="reponse_mixte")]
    res = {"Q401": entree(trace([], decision="mixte", web=web("http://a"), sources=[source_web(1, "http://a")], texte_final="[1]"))}
    assert [e["regle"] for e in md.section_mixte(qs, res)["echecs"]] == ["aucune_source_de_cours"]


# --------------------------------------------------------------------------- réécriture


def suivi(identifiant: str, mots: list[str]):
    return question(identifiant, type="suivi", mots_cles_reecriture=mots, contexte_precedent=["Question précédente ?"])


def test_mots_cles_presents_absents_accentues_et_racines():
    assert md.mots_cles_absents("Quels sont les protocoles de routage ?", ["routage", "protocole"]) == []
    assert md.mots_cles_absents("Que sont les RÉSEAUX locaux ?", ["réseau"]) == []  # casse, accents, pluriel
    assert md.mots_cles_absents("À quoi servent des routeurs ?", ["Routeur"]) == []
    assert md.mots_cles_absents("Parle du routeur", ["routeurs"]) == []  # mot-clé au pluriel, texte au singulier
    assert md.mots_cles_absents("Qu'est-ce que le routage ?", ["rout"]) == []  # racine acceptée
    assert md.mots_cles_absents("Parle de l'ordonnancement", ["ordonnancement", "coopératif"]) == ["coopératif"]
    assert md.mots_cles_absents("", ["pile"]) == ["pile"]


def test_reecriture_taux_causes_et_rappel_des_questions_de_suivi():
    qs = [
        suivi("Q501", ["routage", "protocole"]), suivi("Q502", ["ordonnancement", "coopératif"]), suivi("Q503", ["réseau"]),
        suivi("Q504", ["Routeur"]), suivi("Q505", ["pile"]), suivi("Q506", ["pile"]),
        question("Q507", type="suivi"),  # sans mots-clés : hors de la mesure
    ]  # fmt: skip
    res = {
        "Q501": entree(trace([], question_autonome="Quels sont les protocoles de routage ?")),
        "Q502": entree(trace([], question_autonome="Parle moi de l'ordonnancement")),  # « coopératif » manque
        "Q503": entree(trace([], question_autonome="Que sont les RÉSEAUX locaux ?")),
        "Q504": entree(trace([], question_autonome="À quoi servent des routeurs ?")),
        "Q505": entree(trace([], question_autonome="pile " + "x" * 600)),  # plus de 500 caractères
        "Q506": entree(trace([], question_autonome=None)),  # aucune question autonome
        "Q507": entree(trace([], question_autonome="x")),
    }
    lignes = [  # lignes de la mesure de récupération : suivi (rrf5, rerank5) puis questions isolées
        {"id": "Q501", "type": "suivi", "rrf5": False, "rerank5": False}, {"id": "Q502", "type": "suivi", "rrf5": False, "rerank5": False},
        {"id": "Q503", "type": "suivi", "rrf5": True, "rerank5": True}, {"id": "Q504", "type": "suivi", "rrf5": True, "rerank5": True},
        {"id": "Q505", "type": "suivi", "rrf5": True, "rerank5": True},
        {"id": "Q601", "type": "definition", "rrf5": True, "rerank5": True}, {"id": "Q602", "type": "definition", "rrf5": False, "rerank5": True},
    ]  # fmt: skip
    s = md.section_reecriture(qs, res, lignes)
    # Réussies : Q501, Q503, Q504 -> 3 / 6
    assert (s["reecriture_reussie"]["n"], s["reecriture_reussie"]["d"]) == (3, 6)
    assert {e["id"] for e in s["echecs"]} == {"Q502", "Q505", "Q506"}
    assert [e["trop_longue"] for e in s["echecs"] if e["id"] == "Q505"] == [True]
    c = {k: v["ids"] for k, v in s["causes"].items()}
    assert c["recherche_seule"] == ["Q501"]  # réécriture correcte : la recherche échoue
    assert c["reecriture_et_recherche"] == ["Q502"]
    assert c["reecriture_seule"] == ["Q505"]  # réécriture mauvaise, bon passage retenu malgré tout
    assert c["recherche_non_mesuree"] == ["Q506"]
    # rappel@5 reranking : suivi 3 / 5 ; isolées 2 / 2 ; rappel@5 RRF isolées 1 / 2
    assert (s["rappel_suivi"]["rappel_5_reranking"]["n"], s["rappel_suivi"]["rappel_5_reranking"]["d"]) == (3, 5)
    assert (s["rappel_questions_isolees"]["rappel_5_reranking"]["n"], s["rappel_questions_isolees"]["rappel_5_reranking"]["d"]) == (2, 2)
    assert s["rappel_questions_isolees"]["rappel_5_rrf"]["n"] == 1


# --------------------------------------------------------------------------- retraits


def test_retraits_par_motif_et_taux_sur_les_repondables():
    qs = [question(f"Q60{i}") for i in range(1, 6)] + [question("Q609", comportement_attendu="web_signale_hors_cours")]
    res = {
        "Q601": entree(trace([], retrait={"motif": "sources_insuffisantes"}), statut="retiree", issue="retiree"),
        "Q602": entree(trace([], retrait={"motif": "contenu_non_conforme"}), statut="retiree", issue="retiree"),
        "Q603": entree(trace([], retrait={"motif": "verification_indisponible"}), statut="retiree", issue="retiree"),
        "Q604": entree(trace([])),
        "Q605": entree(trace([])),
        "Q609": entree(trace([], retrait={"motif": "sources_insuffisantes"}), statut="retiree", issue="retiree"),  # pas une question de cours
    }
    s = md.section_retraits(qs, res)
    assert s["questions_de_cours"] == 5
    assert {m: v["ids"] for m, v in s["par_motif"].items() if v["ids"]} == {
        "sources_insuffisantes": ["Q601"], "contenu_non_conforme": ["Q602"], "verification_indisponible": ["Q603"],
    }  # fmt: skip
    assert s["par_motif"]["reponse_trop_longue"]["nombre"] == 0 and s["ids"] == ["Q601", "Q602", "Q603"]
    # taux : 2 retraits de défaut (Q601, Q602) sur 5 répondables ; `verification_indisponible` est une panne de mesure, pas un défaut
    assert (s["taux_de_retrait_repondables"]["n"], s["taux_de_retrait_repondables"]["d"]) == (2, 5)
    assert s["pannes_de_mesure"] == {"nombre": 1, "ids": ["Q603"], "note": s["pannes_de_mesure"]["note"]}


# --------------------------------------------------------------------------- rapport lisible


def test_metriques_completes_et_markdown_sans_texte_ni_emoji():
    qs = [annotee("Q001", ["Cours A"], [3]), decidee("Q002", "web", "web_signale_hors_cours")]
    res = {
        "Q001": entree(trace([passage(0, A, 3)], {0: 3}, sources=[source(1, "p0")], texte_final="Selon le cours [1].")),
        "Q002": entree(trace([], decision="web")),
    }
    m = calculer_metriques(qs, res)
    assert set(m) == {"version", "parametres", "recuperation", "decision", "citations", "precision_citations", "refus_hors_perimetre", "mixte", "reecriture", "retraits"}
    assert m["parametres"]["appel_de_modele"] is False
    texte = "\n".join(markdown_metriques(m))
    for titre in ("## Récupération et reranking", "### Reranking", "### Contenu visuel", "## Décision, citations, refus et réécriture", "### Réécriture", "### Retraits"):
        assert titre in texte
    assert "1 / 1 (100,0 %) non significatif" in texte  # un pourcentage vient toujours avec n / d et la mention d'un petit échantillon
    assert "!" not in texte and not re.search("[\U0001F300-\U0001FAFF☀-➿]", texte)
