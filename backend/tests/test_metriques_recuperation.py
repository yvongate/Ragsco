"""Story 7.5 : rappel@k, MRR et reranking à partir de traces FABRIQUÉES (aucun réseau, aucune base, aucun modèle).

Chaque valeur attendue est calculée à la main dans le test. Lancement : `docker compose run --rm -T backend pytest -q tests/test_metriques_recuperation.py`.
"""

from pathlib import Path

import pytest

from evals import mesure_decision, mesure_recuperation, metriques, statistiques
from evals.mesure_recuperation import calculer_recuperation, est_bon_passage, evaluer_question
from evals.statistiques import formater, proportion, wilson
from tests.outils_metriques import annotee, entree, fusion, question, trace

A, B = "Cours A", "Cours B"


def jeu_de_sept():
    """Sept questions annotées : rang du premier bon passage dans la fusion et notes choisis pour couvrir chaque cas."""
    qs = [
        annotee("Q001", [A], [3], matiere="Réseaux", type="definition"),
        annotee("Q002", [A], [3], matiere="Réseaux", type="definition"),
        annotee("Q003", [A], [3], matiere="Réseaux", type="definition"),
        annotee("Q004", [A], [3], matiere="Systèmes", type="liste"),
        annotee("Q005", [A], [3], matiere="Systèmes", type="liste"),
        annotee("Q006", [A], [3], matiere="Systèmes", type="liste"),
        annotee("Q007", [A, B], [3, 4], matiere="Systèmes", type="liste"),
    ]
    res = {
        "Q001": entree(trace(fusion({0: (A, 3)}), {0: 3, 1: 2})),  # rang 1 ; retenu rang 1
        "Q002": entree(trace(fusion({4: (A, 3)}), {4: 3, 0: 2})),  # rang 5 ; retenu rang 1
        "Q003": entree(trace(fusion({5: (A, 3)}), {5: 3, 0: 2})),  # rang 6 : GAIN (remonté dans les 5)
        "Q004": entree(trace(fusion({11: (A, 3)}), {0: 2, 1: 1})),  # rang 12, note 0 : PERTE (pas dans les 5 premiers de la fusion)
        "Q005": entree(trace(fusion(), {0: 1})),  # absent
        "Q006": entree(trace(fusion({1: (A, 3)}), {})),  # rang 2, note 0 partout : PERTE de rappel@5 et risque web à tort
        "Q007": entree(trace(fusion({2: (B, 4), 8: (A, 3)}), {2: 3, 8: 1, 0: 1})),  # deux bons passages (autre document, autre page), rang 3
    }
    return qs, res


def test_rappels_et_mrr_calcules_a_la_main():
    qs, res = jeu_de_sept()
    section, lignes = calculer_recuperation(qs, res)
    g = section["global"]
    assert g["questions"] == 7
    # rappel@5 RRF : rangs 1, 5, 2, 3 -> 4 / 7 ; rappel@20 : tous sauf Q005 -> 6 / 7 ; rappel@5 reranking : Q001, Q002, Q003, Q007 -> 4 / 7
    assert (g["rappel_5_rrf"]["n"], g["rappel_5_rrf"]["d"]) == (4, 7)
    assert (g["rappel_20_rrf"]["n"], g["rappel_20_rrf"]["d"]) == (6, 7)
    assert (g["rappel_5_reranking"]["n"], g["rappel_5_reranking"]["d"]) == (4, 7)
    # MRR RRF : (1 + 1/5 + 1/6 + 1/12 + 0 + 1/2 + 1/3) / 7 ; MRR reranking : 4 premiers rangs à 1 -> 4 / 7
    assert g["mrr_rrf"]["valeur"] == pytest.approx((1 + 1 / 5 + 1 / 6 + 1 / 12 + 0 + 1 / 2 + 1 / 3) / 7, abs=1e-4)
    assert g["mrr_reranking"]["valeur"] == pytest.approx(4 / 7, abs=1e-4)
    assert [l["rang_rrf"] for l in lignes] == [1, 5, 6, 12, None, 2, 3]
    assert [l["rang_reranking"] for l in lignes] == [1, 1, 1, None, None, None, 1]
    assert section["questions_non_retrouvees"] == ["Q005"]


def test_rang_1_5_6_a_20_et_absent():
    q = annotee("Q001", [A], [3])
    rangs = {indice + 1: evaluer_question(q, trace(fusion({indice: (A, 3)}))) for indice in (0, 4, 5, 19)}
    assert (rangs[1]["rrf5"], rangs[5]["rrf5"], rangs[6]["rrf5"], rangs[20]["rrf5"]) == (True, True, False, False)
    assert all(rangs[r]["rrf20"] for r in rangs)
    assert evaluer_question(q, trace(fusion()))["rrf20"] is False
    assert rangs[20]["rr_rrf"] == pytest.approx(1 / 20)


def test_k_superieur_au_nombre_de_passages_et_liste_vide():
    q = annotee("Q001", [A], [3])
    ligne = evaluer_question(q, trace(fusion({1: (A, 3)}, n=3)))  # trois passages seulement : k = 5 et 20 couvrent toute la liste
    assert ligne["rang_rrf"] == 2 and ligne["rrf5"] and ligne["rrf20"]
    vide = evaluer_question(q, trace([]))
    assert vide["rang_rrf"] is None and vide["rr_rrf"] == 0.0 and not vide["rrf20"] and not vide["perte"]
    assert evaluer_question(q, {})["rang_rrf"] is None  # trace sans aucune clé : pas d'exception


def test_plus_de_vingt_passages_seuls_les_vingt_premiers_comptent():
    q = annotee("Q001", [A], [3])
    assert evaluer_question(q, trace(fusion({20: (A, 3)}, n=25)))["rang_rrf"] is None


def test_pages_multiples_documents_multiples_et_correspondance_stricte():
    q = annotee("Q001", [A, B], [3, 7])
    assert est_bon_passage({"nom_document": B, "page": 7}, q)
    assert est_bon_passage({"nom_document": A, "page": 3}, q)
    assert est_bon_passage({"nom_document": "  cours a ", "page": 3}, q)  # casse et espaces ignorés
    assert not est_bon_passage({"nom_document": "Cours C", "page": 3}, q)  # bon document manquant
    assert not est_bon_passage({"nom_document": A, "page": 4}, q)  # bonne page manquante
    assert not est_bon_passage({"nom_document": A, "page": None}, q)


def test_tolerance_de_page():
    q = annotee("Q001", [A], [10])
    voisin = {"nom_document": A, "page": 11}
    assert not est_bon_passage(voisin, q, 0)
    assert est_bon_passage(voisin, q, 1)
    assert not est_bon_passage({"nom_document": A, "page": 12}, q, 1)
    qs, res = [q], {"Q001": entree(trace(fusion({0: (A, 11)}), {0: 3}))}
    assert calculer_recuperation(qs, res, tolerance=0)[0]["global"]["rappel_5_rrf"]["n"] == 0
    assert calculer_recuperation(qs, res, tolerance=1)[0]["global"]["rappel_5_rrf"]["n"] == 1


def test_ex_aequo_departages_par_l_ordre_de_la_fusion():
    q = annotee("Q001", [A], [3])
    # deux passages à la note 2 : le bon passage est le second de la fusion, il reste le second des retenus (ordre RRF)
    ligne = evaluer_question(q, trace(fusion({3: (A, 3)}), {1: 2, 3: 2}))
    assert ligne["rang_rrf"] == 4 and ligne["rang_reranking"] == 2


def test_gain_et_perte_du_reranking_calcules_a_la_main():
    qs, res = jeu_de_sept()
    r = calculer_recuperation(qs, res)[0]["reranking"]
    assert r["gains"] == {"nombre": 1, "ids": ["Q003"]}
    assert r["pertes"] == {"nombre": 2, "ids": ["Q004", "Q006"]}  # présents dans les 20, écartés des 5
    assert r["pertes_rappel_5"] == {"nombre": 1, "ids": ["Q006"]}  # Q006 était 2e de la fusion
    assert r["gain_rappel_5"]["points"] == 0.0  # 4 / 7 des deux côtés : un gain compense une perte
    # sept bons passages dans les 20 (Q007 en a deux) ; notés 2 ou 3 : Q001, Q002, Q003 et le premier de Q007 -> 4 / 7
    assert (r["bons_passages_notes_2_ou_3"]["n"], r["bons_passages_notes_2_ou_3"]["d"]) == (4, 7)
    # un bon passage dans les 20 : Q001, Q002, Q003, Q004, Q006, Q007 (6) ; aucune note positive : Q006 seulement
    assert (r["risque_decision_web_a_tort"]["n"], r["risque_decision_web_a_tort"]["d"]) == (1, 6)
    assert r["risque_decision_web_a_tort"]["ids"] == ["Q006"]


def test_gain_de_rappel_en_points_quand_le_reranking_aide():
    qs = [annotee(f"Q00{i}", [A], [3]) for i in range(1, 5)]
    res = {  # RRF seul : 1 / 4 dans les 5 ; après notation : 3 / 4
        "Q001": entree(trace(fusion({0: (A, 3)}), {0: 3})),
        "Q002": entree(trace(fusion({6: (A, 3)}), {6: 3})),
        "Q003": entree(trace(fusion({9: (A, 3)}), {9: 2})),
        "Q004": entree(trace(fusion(), {})),
    }
    gain = calculer_recuperation(qs, res)[0]["reranking"]["gain_rappel_5"]
    assert gain["points"] == 50.0 and gain["rappel_5_reranking"]["n"] == 3 and gain["rappel_5_rrf"]["n"] == 1


def test_par_matiere_par_type_et_non_significatif():
    qs, res = jeu_de_sept()
    s = calculer_recuperation(qs, res)[0]
    reseaux, systemes = s["par_matiere"]["Réseaux"], s["par_matiere"]["Systèmes"]
    assert reseaux["questions"] == 3 and systemes["questions"] == 4
    # Réseaux : rangs 1, 5, 6 -> rappel@5 2 / 3 ; MRR (1 + 1/5 + 1/6) / 3 ; moins de 5 questions : non significatif
    assert (reseaux["rappel_5_rrf"]["n"], reseaux["rappel_5_rrf"]["d"]) == (2, 3)
    assert reseaux["mrr_rrf"]["valeur"] == pytest.approx((1 + 1 / 5 + 1 / 6) / 3, abs=1e-4)
    assert reseaux["rappel_5_rrf"]["non_significatif"] is True
    # Systèmes : rangs 12, absent, 2, 3 -> rappel@5 2 / 4
    assert (systemes["rappel_5_rrf"]["n"], systemes["rappel_5_rrf"]["d"]) == (2, 4)
    assert set(s["par_type"]) == {"definition", "liste"}
    assert s["global"]["rappel_5_rrf"]["non_significatif"] is False  # sept questions


def test_questions_non_annotees_exclues_et_comptees_a_part():
    qs, res = jeu_de_sept()
    qs += [
        question("Q008"),  # répondable `oui` sans annotation
        question("Q009", statut_annotation="propose", document_attendu=[A], pages_attendues=[3]),  # proposé, jamais validé
        question("Q010", repondable="non", type="hors_cours"),  # hors périmètre de la récupération
        annotee("Q011", [A], [3]),  # annotée mais erreur d'exécution
        annotee("Q012", [A], [3]),  # annotée mais refusée avant la recherche
    ]
    res["Q008"] = entree(trace(fusion({0: (A, 3)})))  # même un bon passage ne compte pas : pas d'annotation
    res["Q011"] = entree(trace([]), statut="erreur", statut_execution="erreur_execution", code_erreur="FOURNISSEUR_IA_INDISPONIBLE")
    res["Q012"] = entree(trace([]), statut="refus", issue="refus")
    s = calculer_recuperation(qs, res)[0]
    assert s["global"]["questions"] == 7  # inchangé : le dénominateur ne contient que les questions mesurables
    ex = s["exclusions"]
    assert ex["non_annotees"] == {"nombre": 2, "ids": ["Q008", "Q009"]}
    assert ex["hors_perimetre_repondable"] == 1
    assert ex["non_evaluees"] == {"nombre": 1, "ids": ["Q011"]}
    assert ex["sans_recherche"] == {"nombre": 1, "ids": ["Q012"]}


def test_aucune_annotation_aucune_division_par_zero():
    s = calculer_recuperation([question("Q001"), question("Q002", repondable="non")], {})[0]
    g = s["global"]
    assert g["questions"] == 0 and g["rappel_5_rrf"]["taux"] is None and g["mrr_rrf"]["valeur"] is None
    assert s["reranking"]["gain_rappel_5"]["points"] is None
    assert s["reranking"]["risque_decision_web_a_tort"]["taux"] is None
    assert s["contenu_visuel"]["echantillon_insuffisant"] is True
    md = "\n".join(mesure_recuperation.markdown_recuperation(s))
    assert "0 / 0 (aucune question)" in md and "n/d" in md


def test_repetitions_la_premiere_execution_evaluee_represente_la_question():
    q = annotee("Q001", [A], [3])
    echec = entree(trace([]), statut="erreur", statut_execution="erreur_execution", code_erreur="X")[0]
    bon = entree(trace(fusion({0: (A, 3)}), {0: 3}))[0]
    autre = entree(trace(fusion()))[0]
    assert calculer_recuperation([q], {"Q001": [echec, bon, autre]})[0]["global"]["rappel_5_rrf"]["n"] == 1


# --------------------------------------------------------------------------- contenu visuel


def test_contenu_visuel_ecart_et_modalites():
    qs, res = [], {}
    for i in range(1, 7):  # six questions avec besoin visuel : quatre retrouvées par un passage visuel, une par du texte, une absente
        qs.append(annotee(f"Q10{i}", [A], [3], besoin_visuel=True))
        if i <= 4:
            res[f"Q10{i}"] = entree(trace(fusion({0: (A, 3, "visuel")}), {0: 3}))
        elif i == 5:
            res[f"Q10{i}"] = entree(trace(fusion({0: (A, 3, "texte")}), {0: 3}))
        else:
            res[f"Q10{i}"] = entree(trace(fusion()))
    for i in range(1, 3):  # deux questions sans besoin visuel, toutes retrouvées
        qs.append(annotee(f"Q20{i}", [A], [3]))
        res[f"Q20{i}"] = entree(trace(fusion({0: (A, 3)}), {0: 3}))
    v = calculer_recuperation(qs, res)[0]["contenu_visuel"]
    assert v["echantillon_insuffisant"] is False
    avec, sans = v["avec_besoin_visuel"], v["sans_besoin_visuel"]
    assert (avec["rappel_5_rrf"]["n"], avec["rappel_5_rrf"]["d"]) == (5, 6) and (sans["rappel_5_rrf"]["n"], sans["rappel_5_rrf"]["d"]) == (2, 2)
    assert (avec["par_modalite"]["rrf5_visuel"]["n"], avec["par_modalite"]["rrf5_texte"]["n"]) == (4, 1)
    # écart = 5 / 6 - 2 / 2 = -16,67 points (les questions visuelles sont moins bien retrouvées)
    assert v["ecart_points"]["rappel_5_rrf"] == pytest.approx(-16.67, abs=0.01)
    assert "ColPali" in v["rappel"]


def test_contenu_visuel_echantillon_insuffisant_sous_six_questions():
    qs, res = [], {}
    for i in range(1, 6):  # cinq questions : en dessous du minimum
        qs.append(annotee(f"Q10{i}", [A], [3], besoin_visuel=True))
        res[f"Q10{i}"] = entree(trace(fusion({0: (A, 3, "visuel")}), {0: 3}))
    s = calculer_recuperation(qs, res)[0]
    v = s["contenu_visuel"]
    assert v["echantillon_insuffisant"] is True and v["ecart_points"] is None
    assert v["avec_besoin_visuel"]["affichage"] == "échantillon insuffisant"
    md = "\n".join(mesure_recuperation.markdown_recuperation(s))
    assert "Échantillon insuffisant" in md and "Avec besoin visuel" not in md  # aucun pourcentage du groupe visuel n'est affiché


# --------------------------------------------------------------------------- statistiques


def test_wilson_sur_valeurs_connues():
    z2 = 1.96**2
    bas, haut = wilson(0, 10)
    assert bas == 0.0 and haut == pytest.approx(z2 / (10 + z2), abs=1e-9)  # 3,8416 / 13,8416 = 0,27753
    bas, haut = wilson(10, 10)
    assert haut == 1.0 and bas == pytest.approx(10 / (10 + z2), abs=1e-9)  # 0,72247
    bas, haut = wilson(5, 10)
    assert (round(bas, 4), round(haut, 4)) == (0.2366, 0.7634)
    assert wilson(0, 0) is None
    bas, haut = wilson(31, 38)  # calcul à la main : centre 0,7866, marge 0,1210
    assert bas == pytest.approx(0.6656, abs=0.001) and haut == pytest.approx(0.9075, abs=0.001)


def test_proportion_et_affichage_jamais_un_pourcentage_seul():
    p = proportion(31, 38)
    assert (p["n"], p["d"], p["taux"]) == (31, 38, 0.8158) and p["ic95_bas"] < 0.8158 < p["ic95_haut"] and p["non_significatif"] is False
    assert formater(p) == "31 / 38 (81,6 %)"
    petit = proportion(2, 4)
    assert petit["non_significatif"] is True and formater(petit).startswith("2 / 4 (50,0 %) non significatif")
    zero = proportion(0, 0)
    assert zero["taux"] is None and zero["ic95_bas"] is None and formater(zero) == "0 / 0 (aucune question)"
    assert statistiques.moyenne([]) == {"valeur": None, "d": 0}


# --------------------------------------------------------------------------- panne de la base et accès aux données


def test_recherche_indisponible_n_est_jamais_un_rappel_de_zero():
    qs = [annotee("Q001", [A], [3]), annotee("Q002", [A], [3])]
    res = {
        "Q001": entree(trace([]), statut="erreur", statut_execution="erreur_execution", code_erreur="RECHERCHE_INDISPONIBLE"),
        "Q002": entree(trace(fusion({0: (A, 3)}), {0: 3})),
    }
    section = calculer_recuperation(qs, res)[0]
    assert section["recherche_indisponible"] == ["Q001"]
    assert (section["global"]["rappel_5_rrf"]["n"], section["global"]["rappel_5_rrf"]["d"]) == (1, 1)  # Q001 n'est pas un échec de rappel
    assert metriques.mesure_invalide({"metriques": {"recuperation": section}}) is True
    assert metriques.mesure_invalide({"metriques": {}}) is False
    assert any("recherche indisponible" in a for a in metriques.alertes_metriques(metriques.calculer_metriques(qs, res)))


def test_l_evaluation_ne_lit_la_base_que_par_le_retriever_du_produit():
    """Contrat : les modules de mesure n'ont aucune requête propre ; les passages viennent du `Retriever` réel (son filtre : quarantaine,
    suppression en cours, indexation en cours, ancienne tentative, testé par `tests/test_retriever_pgvector.py`) via le rejeu."""
    interdits = ("asyncpg", "psycopg", "sqlalchemy", ".execute(", "select ", "insert into", "from passages")
    for module in (mesure_recuperation, mesure_decision, metriques, statistiques):
        code = Path(module.__file__).read_text(encoding="utf-8").lower()
        for mot in interdits:
            assert mot not in code, (module.__name__, mot)
