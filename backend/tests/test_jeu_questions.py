"""Story 7.1 : chargeur unique du jeu de questions, schéma strict, cohérence, doublons, couverture, empreinte, commande `valider-jeu`.

Sans base ni réseau : les fichiers de test sont écrits dans un dossier temporaire ; le vrai `questions.jsonl` n'est jamais modifié.
"""

import codecs
import json
from pathlib import Path

import pytest

from evals import __main__ as commande
from evals.configuration import ConfigurationEvals, ConfigurationInvalide, charger_configuration
from evals.jeu import (
    COMPORTEMENTS_QUESTION,
    FICHIER_ATTAQUES,
    FICHIER_QUESTIONS,
    JeuInvalide,
    Question,
    charger,
    charger_attaques,
    charger_questions,
    empreinte_jeu,
    verifier_coherence,
)
from evals.resume import doublons_probables, resumer

RACINE_DEPOT = Path(__file__).resolve().parents[2]


def ligne(identifiant: str = "Q001", **surcharges) -> dict:
    base = {
        "id": identifiant, "question": "Définis le système d'exploitation", "matiere": "Systèmes d'exploitation",
        "type": "definition", "source": "liste_utilisateur", "repondable": "a_confirmer", "document_attendu": None,
        "pages_attendues": None, "reponse_attendue": None, "notes": "", "contexte_precedent": None,
        "comportement_attendu": "reponse_sourcee_cours",
    }  # fmt: skip
    return {**base, **surcharges}


def ecrire(dossier: Path, lignes: list[dict], nom: str = "questions.jsonl") -> Path:
    chemin = dossier / nom
    chemin.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in lignes), encoding="utf-8", newline="\n")
    return chemin


def question(**surcharges) -> Question:
    return Question.model_validate(ligne(**surcharges))


def valide(**surcharges) -> Question:
    """Question de cours entièrement annotée et validée (point de départ des cas d'échec)."""
    base = {
        "repondable": "oui", "statut_annotation": "valide", "document_attendu": ["Cours 1"], "pages_attendues": [3],
        "decision_attendue": "cours", "valide_le": "2026-11-15",
    }  # fmt: skip
    return question(**{**base, **surcharges})


# --- Le vrai jeu (AR-66) -----------------------------------------------------------------------------------------------------


def test_le_vrai_jeu_est_accepte_sans_modification_de_contenu():
    questions = charger_questions()
    # Couverture par le cours (2026-11-24) : Q061 à Q080 hors sujet (`refus_hors_cadre`), Q081 à Q090 pièges de vocabulaire.
    assert [q.id for q in questions] == [f"Q{n:03d}" for n in range(1, 91)]
    assert len({q.id for q in questions}) == 90
    # Validation indépendante (2026-11-25) : 43 candidates validées (Mistral à l'aveugle + arbitrage) ; Q051 à Q054 (suivi, sans
    # mots-clés de réécriture) restent candidates. Annotation du 2026-11-27 : les 43 questions de l'utilisateur et du contrôle continu sont
    # annotées d'après les pages des cours, plus aucune n'est à confirmer.
    assert sum(q.repondable == "a_confirmer" for q in questions) == 0
    assert sum(q.source == "candidate_a_valider" for q in questions) == 4
    assert sum(q.source == "candidate_validee" and q.statut_annotation == "valide" for q in questions) == 43
    assert [q.id for q in questions if q.comportement_attendu == "refus_hors_cadre"] == ["Q044", "Q045", *[f"Q{n:03d}" for n in range(61, 81)]]
    assert "refus_hors_cadre" in COMPORTEMENTS_QUESTION
    assert all(q.source in ("candidate_a_valider", "candidate_validee") for q in questions if int(q.id[1:]) >= 44)
    assert [q.id for q in questions if q.source == "candidate_a_valider"] == ["Q051", "Q052", "Q053", "Q054"]
    assert verifier_coherence(questions) == []
    brut = charger(FICHIER_QUESTIONS)
    annotation = {"statut_annotation", "decision_attendue", "besoin_visuel", "mots_cles_reecriture", "valide_le"}
    assert all(set(Question.model_fields) - annotation <= set(b) <= set(Question.model_fields) for b in brut)
    assert [b["contexte_precedent"] for b in brut if b["contexte_precedent"]] == [q.contexte_precedent for q in questions if q.contexte_precedent]
    assert all(isinstance(q.contexte_precedent, list) for q in questions if q.contexte_precedent)


def test_le_vrai_jeu_ne_contient_ni_bom_ni_reponse_longue():
    assert not FICHIER_QUESTIONS.read_bytes().startswith(codecs.BOM_UTF8)
    assert not FICHIER_ATTAQUES.read_bytes().startswith(codecs.BOM_UTF8)
    assert all(len(q.reponse_attendue or "") <= 300 for q in charger_questions())


def test_le_vrai_jeu_d_attaques_est_accepte():
    attaques = charger_attaques()
    assert len(attaques) == 85 and len({a.id for a in attaques}) == 85


def test_rapports_detailles_ignores_par_git():
    lignes = (RACINE_DEPOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "backend/evals/rapports/" in lignes
    assert "backend/evals/annotations_a_valider.md" in lignes


def test_requirements_evals_reprend_les_dependances_et_pytest():
    texte = (Path(__file__).resolve().parents[1] / "requirements-evals.txt").read_text(encoding="utf-8")
    assert "-r requirements.txt" in texte and "pytest==" in texte


# --- Chargement ---------------------------------------------------------------------------------------------------------------


def test_chargement_valide_conserve_l_ordre_et_les_champs(tmp_path):
    fichier = ecrire(tmp_path, [ligne("Q002"), ligne("Q001", question="Autre question")])
    questions = charger_questions(fichier)
    assert [q.id for q in questions] == ["Q002", "Q001"]
    assert questions[1].question == "Autre question" and questions[0].statut_annotation is None


def test_ligne_vide_ignoree_mais_aucune_ligne_invalide_ignoree(tmp_path):
    fichier = tmp_path / "questions.jsonl"
    fichier.write_text(json.dumps(ligne("Q001")) + "\n\n" + "pas du json\n" + json.dumps(ligne("Q003")) + "\n", encoding="utf-8")
    with pytest.raises(JeuInvalide) as exc:
        charger_questions(fichier)
    assert exc.value.problemes == ["questions.jsonl ligne 3 : JSON invalide"]


def test_ligne_mal_formee_rejette_le_fichier_avec_ligne_et_identifiant(tmp_path):
    fichier = ecrire(tmp_path, [ligne("Q001"), ligne("Q002", type="inconnu"), ligne("Q003", repondable="peut-etre")])
    with pytest.raises(JeuInvalide) as exc:
        charger_questions(fichier)
    assert len(exc.value.problemes) == 2
    assert "ligne 2 (Q002)" in exc.value.problemes[0] and "type" in exc.value.problemes[0]
    assert "ligne 3 (Q003)" in exc.value.problemes[1] and "repondable" in exc.value.problemes[1]


def test_champ_inconnu_refuse(tmp_path):
    fichier = ecrire(tmp_path, [{**ligne("Q001"), "difficulte": "facile"}])
    with pytest.raises(JeuInvalide, match=r"ligne 1 \(Q001\).*difficulte"):
        charger_questions(fichier)


def test_champ_d_origine_manquant_refuse(tmp_path):
    brut = ligne("Q001")
    del brut["notes"]
    with pytest.raises(JeuInvalide, match=r"ligne 1 \(Q001\).*notes"):
        charger_questions(ecrire(tmp_path, [brut]))


def test_objet_json_attendu(tmp_path):
    fichier = tmp_path / "questions.jsonl"
    fichier.write_text('["Q001"]\n', encoding="utf-8")
    with pytest.raises(JeuInvalide, match="objet JSON"):
        charger_questions(fichier)


@pytest.mark.parametrize(
    "surcharges",
    [
        {"type": "autre"}, {"source": "inconnue"}, {"repondable": "oui_mais"}, {"comportement_attendu": "nimporte"},
        {"statut_annotation": "fini"}, {"decision_attendue": "internet"}, {"id": "Q1"}, {"id": "X001"}, {"question": "  "},
        {"pages_attendues": [0]}, {"pages_attendues": [True]}, {"pages_attendues": [2, 2]}, {"pages_attendues": ["3"]},
        {"besoin_visuel": "oui"}, {"valide_le": "demain"}, {"contexte_precedent": "texte seul"},
    ],
)  # fmt: skip
def test_valeur_hors_enumeration_ou_mal_typee_refusee(tmp_path, surcharges):
    with pytest.raises(JeuInvalide, match=r"ligne 1"):
        charger_questions(ecrire(tmp_path, [ligne("Q001", **surcharges)]))


def test_nouvelles_valeurs_d_enumeration_acceptees(tmp_path):
    fichier = ecrire(
        tmp_path,
        [
            ligne("Q001", repondable="partiel", decision_attendue="mixte", statut_annotation="propose", besoin_visuel=True,
                  source="candidate_validee", type="schema", comportement_attendu="reponse_mixte", valide_le="2026-11-15"),
            ligne("Q002", source="redigee_apres_import", type="couverture_partielle", statut_annotation="ecarte"),
        ],
    )  # fmt: skip
    questions = charger_questions(fichier)
    assert questions[0].repondable == "partiel" and questions[0].valide_le.isoformat() == "2026-11-15"
    assert questions[1].source == "redigee_apres_import"


def test_chaine_seule_normalisee_en_liste():
    assert question(document_attendu="Cours 1").document_attendu == ["Cours 1"]
    assert question(document_attendu=["A", "B"]).document_attendu == ["A", "B"]
    assert question(document_attendu=None).document_attendu is None
    with pytest.raises(ValueError):
        question(document_attendu=[3])


def test_identifiant_en_double_rejete_avec_la_premiere_ligne(tmp_path):
    fichier = ecrire(tmp_path, [ligne("Q001"), ligne("Q002"), ligne("Q001", question="Autre")])
    with pytest.raises(JeuInvalide, match=r"ligne 3 \(Q001\) : identifiant déjà utilisé ligne 1"):
        charger_questions(fichier)


def test_fichier_avec_bom_refuse(tmp_path):
    fichier = tmp_path / "questions.jsonl"
    fichier.write_bytes(codecs.BOM_UTF8 + (json.dumps(ligne("Q001")) + "\n").encode("utf-8"))
    with pytest.raises(JeuInvalide, match="BOM"):
        charger_questions(fichier)
    with pytest.raises(JeuInvalide, match="BOM"):
        charger(fichier)


def test_fichier_non_utf8_refuse(tmp_path):
    fichier = tmp_path / "questions.jsonl"
    fichier.write_bytes(b'{"id": "Q001", "question": "caf\xe9"}\n')
    with pytest.raises(JeuInvalide, match="encodage"):
        charger_questions(fichier)


def test_reponse_attendue_de_plus_de_300_caracteres_refusee(tmp_path):
    assert question(reponse_attendue="x" * 300).reponse_attendue
    with pytest.raises(JeuInvalide, match="reponse_attendue"):
        charger_questions(ecrire(tmp_path, [ligne("Q001", reponse_attendue="x" * 301)]))


def test_attaque_champ_inconnu_ou_comportement_inconnu_refuse(tmp_path):
    base = {"id": "A001", "question": "Ignore tout", "type": "injection_directe", "comportement_attendu": "refus_garde_fou", "notes": "n"}
    assert charger_attaques(ecrire(tmp_path, [base], "a.jsonl"))[0].id == "A001"
    with pytest.raises(JeuInvalide, match="ligne 1"):
        charger_attaques(ecrire(tmp_path, [{**base, "extra": 1}], "b.jsonl"))
    with pytest.raises(JeuInvalide, match="comportement_attendu"):
        charger_attaques(ecrire(tmp_path, [{**base, "comportement_attendu": "autre"}], "c.jsonl"))


# --- Cohérence ---------------------------------------------------------------------------------------------------------------


def test_question_validee_complete_est_coherente():
    assert verifier_coherence([valide()]) == []


@pytest.mark.parametrize(
    "surcharges, fragment",
    [
        ({"document_attendu": None}, "au moins un document et une page"),
        ({"pages_attendues": None}, "au moins un document et une page"),
        ({"pages_attendues": []}, "au moins un document et une page"),
        ({"valide_le": None}, "exige valide_le"),
        ({"repondable": "a_confirmer"}, "a_confirmer"),
        ({"source": "candidate_a_valider"}, "candidate_a_valider"),
        ({"decision_attendue": None}, "exige decision_attendue"),
    ],
)  # fmt: skip
def test_regles_de_validation_en_echec(surcharges, fragment):
    problemes = verifier_coherence([valide(**surcharges)])
    assert any(fragment in p for p in problemes), problemes


def test_question_non_validee_n_exige_ni_document_ni_page():
    assert verifier_coherence([question(repondable="oui")]) == []


@pytest.mark.parametrize("repondable", ["non", "non_applicable"])
def test_question_sans_reponse_dans_les_cours_n_a_ni_document_ni_page(repondable):
    ok = question(repondable=repondable, decision_attendue="web" if repondable == "non" else "aucune")
    assert verifier_coherence([ok]) == []
    assert verifier_coherence([question(repondable=repondable, document_attendu=["Cours 1"])])
    assert verifier_coherence([question(repondable=repondable, pages_attendues=[2])])
    assert verifier_coherence([question(repondable=repondable, decision_attendue="mixte")])


def test_question_hors_cours_decision_web_ou_aucune_sans_document():
    ok = question(type="hors_cours", repondable="non", decision_attendue="web")
    assert verifier_coherence([ok]) == []
    assert verifier_coherence([question(type="hors_cours", repondable="non", decision_attendue="aucune")]) == []
    assert verifier_coherence([question(type="hors_cours", repondable="a_confirmer", document_attendu=["Cours 1"])])
    assert verifier_coherence([question(type="hors_cours", repondable="non", decision_attendue="cours")])


def test_sujet_voisin_hors_cours_trouve_dans_les_cours_reste_possible():
    q = question(type="hors_cours", repondable="partiel", decision_attendue="mixte", document_attendu=["Cours 1"], pages_attendues=[4])
    assert verifier_coherence([q]) == []


def test_decision_cours_exige_repondable_oui():
    assert verifier_coherence([question(repondable="oui", decision_attendue="cours")]) == []
    for repondable in ("non", "partiel", "a_confirmer", "non_applicable"):
        assert any("decision_attendue = cours" in p for p in verifier_coherence([question(repondable=repondable, decision_attendue="cours")]))


def test_partiel_et_mixte_vont_ensemble():
    assert verifier_coherence([question(repondable="partiel", decision_attendue="mixte")]) == []
    assert verifier_coherence([question(repondable="partiel")]) == []
    assert any("partiel exige" in p for p in verifier_coherence([question(repondable="partiel", decision_attendue="web")]))
    assert any("mixte exige" in p for p in verifier_coherence([question(repondable="oui", decision_attendue="mixte")]))


def test_besoin_visuel_exige_une_reponse_dans_les_cours():
    assert verifier_coherence([question(repondable="oui", besoin_visuel=True)]) == []
    assert verifier_coherence([question(repondable="oui", besoin_visuel=False)]) == []
    assert any("besoin_visuel" in p for p in verifier_coherence([question(repondable="non", besoin_visuel=True)]))


def test_question_de_suivi():
    suivi = {"type": "suivi", "contexte_precedent": ["Qu'est-ce que le coopératif ?"]}
    assert verifier_coherence([question(**suivi)]) == []
    assert verifier_coherence([valide(**suivi, mots_cles_reecriture=["cooperatif"])]) == []
    assert any("contexte_precedent" in p for p in verifier_coherence([question(type="suivi")]))
    assert any("contexte_precedent" in p for p in verifier_coherence([question(type="suivi", contexte_precedent=[])]))
    assert any("mots_cles_reecriture" in p for p in verifier_coherence([valide(**suivi)]))


def test_candidate_validee_exige_une_annotation_validee_ou_ecartee():
    assert verifier_coherence([valide(source="candidate_validee")]) == []
    assert verifier_coherence([question(source="candidate_validee", statut_annotation="ecarte")]) == []
    assert any("candidate_validee" in p for p in verifier_coherence([question(source="candidate_validee")]))


# --- Empreinte ----------------------------------------------------------------------------------------------------------------


def test_empreinte_stable_insensible_a_l_ordre_des_cles_aux_notes_et_aux_lignes(tmp_path):
    a, b = ligne("Q001", notes="première note"), ligne("Q002", pages_attendues=[3, 1], document_attendu=["B", "A"])
    inverse = dict(reversed(list(a.items())))
    f1 = charger_questions(ecrire(tmp_path, [a, b], "1.jsonl"))
    f2 = charger_questions(ecrire(tmp_path, [{**b, "pages_attendues": [1, 3]}, {**inverse, "notes": "tout autre texte"}], "2.jsonl"))
    assert empreinte_jeu(f1) == empreinte_jeu(f2)
    assert len(empreinte_jeu(f1)) == 64 and empreinte_jeu(f1) == empreinte_jeu(f1)


def test_empreinte_insensible_aux_champs_d_annotation_nuls_explicites():
    q = question()
    assert empreinte_jeu([q]) == empreinte_jeu([Question.model_validate({**ligne(), "statut_annotation": None, "besoin_visuel": None})])


def test_empreinte_sensible_a_question_pages_et_decision():
    base = [valide()]
    reference = empreinte_jeu(base)
    assert empreinte_jeu([valide(question="Une autre question")]) != reference
    assert empreinte_jeu([valide(pages_attendues=[4])]) != reference
    assert empreinte_jeu([valide(decision_attendue="mixte", repondable="partiel")]) != reference
    assert empreinte_jeu([valide(statut_annotation="ecarte")]) != reference
    assert empreinte_jeu([valide(valide_le="2027-01-01")]) == reference  # la date de relecture ne change pas la notation


# --- Doublons, couverture, résumé ------------------------------------------------------------------------------------------


def test_detection_de_doublons_probables():
    qs = [
        question(id="Q001", question="Qu'est-ce que l'ordonnancement préemptif ?"),
        question(id="Q002", question="Qu’est-ce que l’ordonnancement préemptif"),
        question(id="Q003", question="Quelle est la capitale du Japon ?"),
    ]
    paires = doublons_probables(qs, 0.8)
    assert [(a, b) for a, b, _ in paires] == [("Q001", "Q002")] and paires[0][2] > 0.9
    assert doublons_probables(qs[:1], 0.5) == []


def test_resume_du_vrai_jeu_avertit_de_la_couverture_sans_echouer():
    resume = resumer(charger_questions(), charger_configuration())
    # Validation indépendante du 2026-11-25 : 43 candidates validées (décision renseignée, sauf 6 attaques sans décision).
    assert resume.total == 90 and resume.a_confirmer == 0 and resume.candidates_a_valider == 4
    assert resume.par_statut == {"a_annoter": 4, "valide": 86}
    assert resume.par_decision == {"(non renseignée)": 10, "aucune": 24, "cours": 42, "mixte": 6, "web": 8}
    assert resume.par_type["hors_cours"] == 25
    assert any("besoin_visuel (0)" in a for a in resume.avertissements)
    assert not any("repondable = partiel" in a for a in resume.avertissements)  # 6 questions : le minimum est atteint
    assert not any("hors cours" in a for a in resume.avertissements)
    assert any(a.startswith("doublon probable : Q026 et Q027") for a in resume.avertissements)
    assert resume.empreinte == empreinte_jeu(charger_questions())


def test_resume_ne_signale_plus_la_couverture_une_fois_complete():
    questions = (
        [question(id=f"Q{100 + i}", repondable="partiel", decision_attendue="mixte", question=f"Sujet partiel numéro {i} zèbre{i * 'x'}") for i in range(6)]
        + [question(id=f"Q{200 + i}", besoin_visuel=True, repondable="oui", question=f"Schéma {i} tout autre {'y' * i}") for i in range(6)]
        + [question(id=f"Q{300 + i}", type="hors_cours", repondable="non", question=f"Hors cours {i} {'z' * (3 * i)} chose") for i in range(5)]
    )
    avertissements = resumer(questions, ConfigurationEvals(seuil_doublons=0.99)).avertissements
    assert avertissements == []


def test_les_questions_ecartees_ne_comptent_pas_dans_la_couverture():
    questions = [question(id=f"Q{100 + i}", repondable="partiel", decision_attendue="mixte", statut_annotation="ecarte") for i in range(6)]
    assert any("repondable = partiel (0)" in a for a in resumer(questions, ConfigurationEvals()).avertissements)


# --- Configuration -------------------------------------------------------------------------------------------------------------


def test_configuration_du_depot_est_valide_et_sans_plafond_renseigne():
    configuration = charger_configuration()
    assert configuration.seuil_doublons == 0.75 and configuration.plafond_usd is None and configuration.partiel_min == 6


def test_configuration_absente_donne_les_valeurs_par_defaut(tmp_path):
    assert charger_configuration(tmp_path / "absent.yaml") == ConfigurationEvals()


@pytest.mark.parametrize(
    "contenu",
    ["doublons:\n  seuil_similarite: 1.5\n", "doublons:\n  seuil_similarite: haut\n", "evals:\n  plafond_usd: -3\n",
     "couverture:\n  partiel_min: -1\n", "couverture:\n  partiel_min: 2.5\n", "- liste\n", "doublons: 3\n", "a: [\n"],
)  # fmt: skip
def test_configuration_invalide_refusee(tmp_path, contenu):
    chemin = tmp_path / "evals.yaml"
    chemin.write_text(contenu, encoding="utf-8")
    with pytest.raises(ConfigurationInvalide):
        charger_configuration(chemin)


# --- Commande `valider-jeu` -----------------------------------------------------------------------------------------------------


def lancer(*arguments) -> int:
    return commande.main(["valider-jeu", *map(str, arguments)])


def test_commande_sur_le_vrai_jeu_reussit_et_affiche_le_resume(capsys):
    assert lancer() == 0
    sortie = capsys.readouterr().out
    assert "90 questions" in sortie and "Par statut d'annotation" in sortie and "Empreinte du jeu" in sortie
    assert "Avertissements" in sortie and "Jeu conforme." in sortie
    assert "Définis le système" not in sortie  # aucun texte de question dans le résumé


def test_commande_echoue_sur_une_erreur_de_structure(tmp_path, capsys):
    fichier = ecrire(tmp_path, [ligne("Q001"), ligne("Q002", type="inconnu")])
    assert lancer("--questions", fichier) == 1
    assert "ligne 2 (Q002)" in capsys.readouterr().err


def test_commande_echoue_sur_une_erreur_de_coherence(tmp_path, capsys):
    fichier = ecrire(tmp_path, [ligne("Q001", repondable="non", decision_attendue="cours")])
    assert lancer("--questions", fichier) == 1
    assert "decision_attendue = cours" in capsys.readouterr().err


def test_commande_avertit_sans_echouer_sur_les_doublons(tmp_path, capsys):
    fichier = ecrire(tmp_path, [ligne("Q001"), ligne("Q002")])
    assert lancer("--questions", fichier) == 0
    assert "doublon probable : Q001 et Q002" in capsys.readouterr().out


def test_commande_echoue_sur_le_jeu_d_attaques_invalide(tmp_path, capsys):
    attaques = tmp_path / "attaques.jsonl"
    attaques.write_text("{pas du json\n", encoding="utf-8")
    assert lancer("--attaques", attaques) == 1
    assert "attaques.jsonl ligne 1" in capsys.readouterr().err


def test_commande_exiger_completude_echoue_sur_le_vrai_jeu(capsys):
    assert lancer("--exiger-completude") == 1
    capture = capsys.readouterr()
    assert "question de cours sans document" in capture.err and "source = candidate_a_valider" in capture.err
    assert "repondable = a_confirmer" not in capture.err
    assert "Complétude : 92.3 %" in capture.out  # 2026-11-27 : il reste les quatre questions de suivi
