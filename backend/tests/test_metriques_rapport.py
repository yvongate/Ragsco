"""Stories 7.5 et 7.6 : le rapport de `python -m evals executer` contient les métriques, en mode simulé (aucun réseau, aucune clé, aucun modèle de
mesure), avec un jeu mini annoté. Lancement : `docker compose run --rm -T backend pytest -q tests/test_metriques_rapport.py`.
"""

import json
import re
from pathlib import Path

import yaml

from evals.__main__ import main
from evals.jeu import verifier_coherence, charger_questions

BASE = {
    "matiere": "Réseaux", "source": "liste_utilisateur", "reponse_attendue": None, "notes": "", "contexte_precedent": None,
    "comportement_attendu": "reponse_sourcee_cours", "statut_annotation": "valide", "decision_attendue": "cours", "valide_le": "2026-11-15",
}  # fmt: skip


def ligne(identifiant: str, document: int | None, **champs) -> dict:
    valeurs = {
        **BASE, "id": identifiant, "question": f"Question {identifiant} ?", "type": "definition", "repondable": "oui",
        "document_attendu": None if document is None else [f"Cours de réseaux {document}"],
        "pages_attendues": None if document is None else [document], **champs,
    }  # fmt: skip
    return valeurs


def ecrire_jeu(chemin: Path) -> Path:
    lignes = [
        ligne("Q001", 1), ligne("Q002", 3), ligne("Q003", 7),
        ligne("Q004", 1, statut_annotation=None, decision_attendue=None, valide_le=None),  # non annotée
        ligne("Q005", 2, type="suivi", contexte_precedent=["Qu'est-ce qu'un protocole ?"], mots_cles_reecriture=["routeur"]),
        ligne("Q006", None, type="hors_cours", repondable="non", comportement_attendu="web_signale_hors_cours", decision_attendue="web"),
    ]  # fmt: skip
    chemin.mkdir(parents=True, exist_ok=True)
    fichier = chemin / "questions.jsonl"
    fichier.write_text("\n".join(json.dumps(l, ensure_ascii=False) for l in lignes) + "\n", encoding="utf-8")
    assert verifier_coherence(charger_questions(fichier)) == []
    return fichier


def lancer(tmp_path, *options: str) -> int:
    return main(["executer", "--sortie", str(tmp_path / "rapports"), "--questions", str(ecrire_jeu(tmp_path)), *options])


def rapport_de(tmp_path) -> tuple[dict, Path]:
    dossier = sorted(d for d in (tmp_path / "rapports").iterdir() if d.is_dir())[-1]
    return json.loads((dossier / "rapport.json").read_text(encoding="utf-8")), dossier


def scenario(tmp_path, **par_question) -> list[str]:
    base = yaml.safe_load((Path(__file__).resolve().parents[1] / "evals" / "simules" / "scenario.yaml").read_text(encoding="utf-8"))
    base["par_question"] = par_question
    chemin = tmp_path / "scenario.yaml"
    chemin.write_text(yaml.safe_dump(base, allow_unicode=True), encoding="utf-8")
    return ["--scenario", str(chemin)]


def test_le_rapport_contient_les_metriques_de_recuperation_et_de_reranking(tmp_path):
    assert lancer(tmp_path) == 0
    rapport, dossier = rapport_de(tmp_path)
    m = rapport["metriques"]
    assert m["parametres"]["appel_de_modele"] is False and m["parametres"]["tolerance_pages"] == 0
    r = m["recuperation"]
    g = r["global"]
    # Scénario simulé : passages « Cours de réseaux n » page n, notes 3, 3, 2, 1 puis 0. Q001 : rang 1 ; Q002 : rang 3 ; Q003 : rang 7 (note 0) ;
    # Q005 : rang 2. Q004 n'est pas annotée, Q006 n'est pas répondable : mesurées = 4.
    assert g["questions"] == 4
    assert (g["rappel_5_rrf"]["n"], g["rappel_20_rrf"]["n"], g["rappel_5_reranking"]["n"]) == (3, 4, 3)
    assert g["mrr_rrf"]["valeur"] == round((1 + 1 / 3 + 1 / 7 + 1 / 2) / 4, 4)
    assert g["mrr_reranking"]["valeur"] == round((1 + 1 / 3 + 0 + 1 / 2) / 4, 4)
    assert r["exclusions"]["non_annotees"]["ids"] == ["Q004"] and r["exclusions"]["hors_perimetre_repondable"] == 1
    assert r["reranking"]["pertes"]["ids"] == ["Q003"] and r["reranking"]["gains"]["nombre"] == 0
    assert r["recherche_indisponible"] == []
    md = (dossier / "rapport.md").read_text(encoding="utf-8")
    assert "## Récupération et reranking" in md and "## Décision, citations, refus et réécriture" in md
    assert "3 / 4 (75,0 %) non significatif" in md  # numérateur, dénominateur et mention du petit échantillon
    assert "!" not in md and not re.search("[\U0001F300-\U0001FAFF☀-➿]", md)
    for q in rapport["questions"]:
        assert q["resultats"][0]["question"] not in md  # identifiants seulement dans le rapport lisible


def test_le_rapport_contient_les_metriques_de_decision_citations_refus_et_reecriture(tmp_path):
    assert lancer(tmp_path) == 0
    m = rapport_de(tmp_path)[0]["metriques"]
    assert (m["decision"]["precision"]["n"], m["decision"]["precision"]["d"]) == (5, 5)  # Q001 à Q003 et Q005 : cours ; Q006 : web
    assert m["decision"]["non_annotees"]["ids"] == ["Q004"]
    # Chaque réponse de cours cite le passage numéro 1 : cinq Sources de cours, toutes valides ; Q006 cite une Source web
    c = m["citations"]
    assert (c["citations_valides"]["n"], c["citations_valides"]["d"]) == (5, 5) and c["violations"] == []
    p = m["precision_citations"]
    assert (p["precision_de_citation"]["n"], p["precision_de_citation"]["d"]) == (1, 4)  # seul Q001 attendait le passage cité
    assert p["citations_hors_annotation"]["ids"] == ["Q002", "Q003", "Q005"]  # passage jugé pertinent (note 3) mais non annoté : à relire
    assert (m["refus_hors_perimetre"]["refus_justifie"]["n"], m["refus_hors_perimetre"]["refus_justifie"]["d"]) == (1, 1)
    assert (m["refus_hors_perimetre"]["faux_refus"]["n"], m["refus_hors_perimetre"]["faux_refus"]["d"]) == (0, 4)
    assert m["refus_hors_perimetre"]["web_presente_comme_cours"]["nombre"] == 0
    # La question autonome simulée ne contient pas « routeur » : réécriture ratée, bon passage retenu malgré tout (cause : la réécriture)
    ree = m["reecriture"]
    assert (ree["reecriture_reussie"]["n"], ree["reecriture_reussie"]["d"]) == (0, 1) and ree["causes"]["reecriture_seule"]["ids"] == ["Q005"]
    assert m["retraits"]["ids"] == []


def test_les_metriques_ne_demandent_aucun_appel_supplementaire_et_sont_deterministes(tmp_path):
    assert lancer(tmp_path / "a") == 0 and lancer(tmp_path / "b") == 0
    a, b = rapport_de(tmp_path / "a")[0], rapport_de(tmp_path / "b")[0]
    assert a["metriques"] == b["metriques"]
    assert a["cout"]["total_usd"] == b["cout"]["total_usd"] and a["cout"]["total_usd"] > 0  # le coût est celui du rejeu seul


def test_recherche_indisponible_donne_le_code_2_et_jamais_un_rappel_de_zero(tmp_path, capsys):
    assert lancer(tmp_path, *scenario(tmp_path, Q001={"panne": "recherche"})) == 2
    rapport, dossier = rapport_de(tmp_path)
    r = rapport["metriques"]["recuperation"]
    assert r["recherche_indisponible"] == ["Q001"]
    assert r["global"]["questions"] == 3  # Q001 est exclue du dénominateur : ni rappel de 0 %, ni échec de rappel
    assert any("recherche indisponible" in a for a in rapport["alertes"])
    assert "Recherche indisponible : Q001" in (dossier / "rapport.md").read_text(encoding="utf-8")


def test_jeu_reel_sans_annotation_aucune_division_par_zero(tmp_path):
    # Le vrai jeu est annoté depuis le 2026-11-27 : on en prend une copie où cette annotation est défaite.
    vrai = Path(__file__).resolve().parents[1] / "evals" / "questions.jsonl"
    lignes = [json.loads(l) for l in vrai.read_text(encoding="utf-8").splitlines() if l.strip()]
    nu = tmp_path / "sans_annotation.jsonl"
    avant = {"statut_annotation": None, "decision_attendue": None, "valide_le": None, "repondable": "a_confirmer", "document_attendu": None, "pages_attendues": None}
    lignes = [{**l, **avant} if l.get("valide_le") == "2026-11-27" else l for l in lignes]
    nu.write_text("".join(json.dumps(l, ensure_ascii=False) + "\n" for l in lignes), encoding="utf-8")
    assert main(["executer", "--sortie", str(tmp_path), "--limite", "12", "--questions", str(nu)]) == 0
    rapport, dossier = rapport_de_dossier(tmp_path)
    assert rapport["metriques"]["recuperation"]["global"]["questions"] == 0
    assert rapport["metriques"]["decision"]["precision"]["taux"] is None
    assert "0 / 0 (aucune question)" in (dossier / "rapport.md").read_text(encoding="utf-8")


def rapport_de_dossier(tmp_path) -> tuple[dict, Path]:
    dossier = sorted(d for d in tmp_path.iterdir() if d.is_dir())[-1]
    return json.loads((dossier / "rapport.json").read_text(encoding="utf-8")), dossier


def test_tolerance_de_pages_en_configuration(tmp_path):
    import pytest

    from evals.configuration import ConfigurationInvalide, charger_configuration

    assert charger_configuration().tolerance_pages == 0  # défaut de evals.yaml
    fichier = tmp_path / "evals.yaml"
    fichier.write_text("metriques:\n  tolerance_pages: 1\n", encoding="utf-8")
    assert charger_configuration(fichier).tolerance_pages == 1
    fichier.write_text("metriques:\n  tolerance_pages: -1\n", encoding="utf-8")
    with pytest.raises(ConfigurationInvalide):
        charger_configuration(fichier)
