"""Story 7.4 : commande `python -m evals executer` en mode simulé (aucun réseau, aucune clé), rapport, plafond, reprise, codes de sortie.

Lancement : `docker compose run --rm -T backend pytest -q tests/test_commande_evaluation.py`.
"""

import json
import re
import statistics
from pathlib import Path

import pytest
import yaml

from evals.__main__ import main
from evals.cout import charger_tarifs, estimer
from evals.jeu import charger_questions
from evals.simules import MODELES_SIMULES

RACINE_DEPOT = Path(__file__).resolve().parents[2]
CHAMPS_ENTETE = (
    "date", "mode", "empreinte_jeu", "empreinte_corpus", "commit_git", "depot", "modeles", "prompts", "guardrails_version",
    "parametres_recherche", "options", "duree_s", "cout_usd",
)  # fmt: skip


def lancer(tmp_path, *options: str) -> int:
    return main(["executer", "--sortie", str(tmp_path), *options])


def rapport_de(tmp_path) -> tuple[dict, Path]:
    dossiers = sorted(d for d in tmp_path.iterdir() if d.is_dir())
    dossier = dossiers[-1]
    return json.loads((dossier / "rapport.json").read_text(encoding="utf-8")), dossier


def scenario(tmp_path, **par_question) -> list[str]:
    base = yaml.safe_load((Path(__file__).resolve().parents[1] / "evals" / "simules" / "scenario.yaml").read_text(encoding="utf-8"))
    base["par_question"] = par_question
    chemin = tmp_path / "scenario.yaml"
    chemin.write_text(yaml.safe_dump(base, allow_unicode=True), encoding="utf-8")
    return ["--scenario", str(chemin)]


# --------------------------------------------------------------------------- rapport complet


def test_rapport_complet_sur_le_jeu_entier(tmp_path):
    assert lancer(tmp_path) == 0
    rapport, dossier = rapport_de(tmp_path)
    for champ in CHAMPS_ENTETE:
        assert champ in rapport["entete"], champ
    assert re.fullmatch(r"\d{8}-\d{6}", dossier.name)
    e, c = rapport["entete"], rapport["comptes"]
    assert e["mode"] == "simule" and e["empreinte_corpus"] == "simule" and len(e["empreinte_jeu"]) == 64
    assert e["options"] == {"filtre": [], "limite": None, "mode": "simule", "plafond_usd": None, "repetitions": 1, "reprise": False, "sans_juge": False, "web": "rejeu"}
    assert e["modeles"]["principal"] == MODELES_SIMULES["principal"] and e["guardrails_version"] is not None
    attendues = [q for q in charger_questions() if q.statut_annotation != "ecarte"]
    assert c["questions"] == c["questions_rejouees"] == len(attendues) and c["executions"] >= len(attendues)
    assert c["erreur_execution"] == 0 and sum(c["par_statut"].values()) == c["evaluees"]
    assert rapport["etat"] == {"partiel": False, "incomplet": False, "raison_arret": None, "reprise": None}
    assert rapport["cout"]["total_usd"] > 0 and set(rapport["cout"]["par_question_usd"]) == {q.id for q in attendues}
    assert {"recuperation", "decision", "citations"} <= set(rapport["metriques"]) and all("trace" in r for q in rapport["questions"] for r in q["resultats"])
    assert (dossier / "rapport.md").exists()


def test_rapport_markdown_sans_texte_ni_emoji_ni_exclamation(tmp_path):
    assert lancer(tmp_path) == 0
    rapport, dossier = rapport_de(tmp_path)
    md = (dossier / "rapport.md").read_text(encoding="utf-8")
    assert md.startswith("# Rapport d'évaluation") and "| Métrique | Valeur | Seuil | État |" in md
    assert md.index("## Synthèse") < md.index("## En-tête") < md.index("## Détail par type de question")
    assert "!" not in md and not re.search("[\U0001F300-\U0001FAFF☀-➿]", md)
    for q in rapport["questions"][:60]:
        assert q["resultats"][0]["question"] not in md
        if q["resultats"][0]["texte"]:
            assert q["resultats"][0]["texte"] not in md
    assert "Q001" not in md or "identifiants" in md  # seuls des identifiants peuvent apparaître
    assert any(r["question"] for q in rapport["questions"] for r in q["resultats"])  # le texte reste dans rapport.json


def test_aucun_texte_de_question_dans_les_journaux_ni_a_l_ecran(tmp_path, caplog, capsys):
    with caplog.at_level("DEBUG"):
        assert lancer(tmp_path, "--limite", "8") == 0
    rapport, _ = rapport_de(tmp_path)
    sortie = capsys.readouterr().out + "\n".join(r.getMessage() for r in caplog.records)
    for q in rapport["questions"]:
        assert q["resultats"][0]["question"] not in sortie


def test_les_rapports_sont_ignores_par_git():
    lignes = (RACINE_DEPOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "backend/evals/rapports/" in lignes


# --------------------------------------------------------------------------- codes de sortie


def test_code_0_puis_1_quand_les_erreurs_d_execution_depassent_5_pourcent(tmp_path):
    assert lancer(tmp_path / "a", "--limite", "10") == 0
    pannes = {f"Q{n:03d}": {"panne": "fournisseur_ia"} for n in range(1, 4)}  # 3 sur 10 : 30 %
    assert lancer(tmp_path / "b", "--limite", "10", *scenario(tmp_path, **pannes)) == 1
    rapport, dossier = rapport_de(tmp_path / "b")
    assert rapport["alertes_bloquantes"] and "erreurs d'exécution" in rapport["alertes_bloquantes"][0]
    assert "Alertes" in (dossier / "rapport.md").read_text(encoding="utf-8")


def test_code_2_pour_une_execution_invalide(tmp_path, capsys):
    assert lancer(tmp_path, "--filtre", "id=Q999") == 2  # aucune question
    assert lancer(tmp_path, "--filtre", "couleur=rouge") == 2
    assert lancer(tmp_path, "--limite", "0") == 2
    assert lancer(tmp_path, "--repetitions", "0") == 2
    assert lancer(tmp_path, "--web", "reel") == 2  # le web réel exige le mode réel
    assert main(["executer", "--questions", str(tmp_path / "absent.jsonl"), "--sortie", str(tmp_path)]) == 2
    assert not any(tmp_path.glob("2*"))  # rien d'écrit
    assert "Erreur" in capsys.readouterr().err


def test_jeu_incoherent_est_refuse(tmp_path):
    ligne = json.loads((Path(__file__).resolve().parents[1] / "evals" / "questions.jsonl").read_text(encoding="utf-8").splitlines()[0])
    ligne.update(type="suivi", contexte_precedent=None)  # une question de suivi sans contexte
    jeu = tmp_path / "jeu.jsonl"
    jeu.write_text(json.dumps(ligne, ensure_ascii=False) + "\n", encoding="utf-8")
    assert main(["executer", "--questions", str(jeu), "--sortie", str(tmp_path / "r")]) == 2


# --------------------------------------------------------------------------- plafond de coût, reprise


def _cout_des_dix(tmp_path) -> float:
    assert lancer(tmp_path / "ref", "--limite", "10") == 0
    return rapport_de(tmp_path / "ref")[0]["cout"]["total_usd"]


def test_plafond_a_80_pourcent_avertit_sans_arreter(tmp_path):
    total = _cout_des_dix(tmp_path)
    assert lancer(tmp_path / "x", "--limite", "10", "--plafond-usd", str(total * 1.15)) == 0
    rapport, _ = rapport_de(tmp_path / "x")
    assert any("% du plafond" in a for a in rapport["alertes"]) and rapport["etat"]["incomplet"] is False


def test_plafond_a_100_pourcent_arrete_proprement_code_2_rapport_partiel_incomplet(tmp_path):
    total = _cout_des_dix(tmp_path)
    assert lancer(tmp_path / "x", "--limite", "10", "--plafond-usd", str(total * 0.55)) == 2
    rapport, dossier = rapport_de(tmp_path / "x")
    assert rapport["etat"]["incomplet"] is True and rapport["etat"]["raison_arret"] == "plafond_cout"
    assert 0 < rapport["comptes"]["questions_rejouees"] < 10
    assert "incomplet" in (dossier / "rapport.md").read_text(encoding="utf-8")


def test_reprise_ne_rejoue_ni_ne_refacture_les_questions_terminees(tmp_path):
    total = _cout_des_dix(tmp_path)
    assert lancer(tmp_path / "x", "--limite", "10", "--plafond-usd", str(total * 0.55)) == 2
    interrompu, dossier = rapport_de(tmp_path / "x")
    fichiers = list((dossier / "resultats").glob("*.json"))
    assert any(json.loads(f.read_text(encoding="utf-8"))["statut_execution"] == "interrompu" for f in fichiers)  # arrêt au milieu d'une question
    deja = {f: f.stat().st_mtime_ns for f in fichiers if json.loads(f.read_text(encoding="utf-8"))["statut_execution"] == "evalue"}
    assert deja
    # Un plafond supérieur au coût total reprend la suite ; le coût cumulé est celui d'une exécution complète (rien refacturé deux fois).
    assert lancer(tmp_path / "x", "--limite", "10", "--plafond-usd", str(total * 2), "--reprendre", str(dossier)) == 0
    final, _ = rapport_de(tmp_path / "x")
    assert final["etat"]["reprise"] == {"dossier": dossier.name, "executions_reprises": len(deja)}
    assert final["comptes"]["questions_rejouees"] == 10 and final["etat"]["incomplet"] is False
    assert total <= final["cout"]["total_usd"] < total * 1.3  # le coût déjà engagé par la question interrompue reste compté, rien d'autre ne l'est deux fois
    assert all(f.stat().st_mtime_ns == t for f, t in deja.items())  # les fichiers terminés n'ont pas été réécrits


def test_reprise_refusee_si_le_lancement_a_change(tmp_path):
    assert lancer(tmp_path / "x", "--limite", "4") == 0
    _, dossier = rapport_de(tmp_path / "x")
    assert lancer(tmp_path / "x", "--limite", "5", "--reprendre", str(dossier)) == 2
    assert lancer(tmp_path / "x", "--limite", "4", "--reprendre", str(tmp_path / "inconnu")) == 2


# --------------------------------------------------------------------------- erreur_execution, partiel, répétitions


def test_erreur_execution_comptee_a_part_et_exclue_des_moyennes(tmp_path):
    assert lancer(tmp_path, "--limite", "10", *scenario(tmp_path, Q002={"panne": "fournisseur_ia"})) == 1  # 10 % : au-dessus de 5 %
    rapport, _ = rapport_de(tmp_path)
    c = rapport["comptes"]
    assert c["erreur_execution"] == 1 and c["evaluees"] == 9 and "erreur_execution" not in c["par_statut"]
    erreur = next(q for q in rapport["questions"] if q["id"] == "Q002")["resultats"][0]
    assert erreur["statut_execution"] == "erreur_execution" and erreur["code_erreur"] == "FOURNISSEUR_IA_INDISPONIBLE"
    durees = [r["duree_ms"] for q in rapport["questions"] for r in q["resultats"] if r["statut_execution"] == "evalue"]
    assert rapport["moyennes"]["duree_ms_moyenne"] == pytest.approx(statistics.fmean(durees), abs=0.01)
    assert len(durees) == 9
    assert rapport["alertes_bloquantes"]
    assert any("usage manquant" in a for a in rapport["alertes"])  # la panne a coûté des jetons estimés : coût sous-estimé signalé


def test_filtre_et_limite_marquent_le_rapport_partiel(tmp_path):
    assert lancer(tmp_path / "a", "--limite", "3") == 0
    assert rapport_de(tmp_path / "a")[0]["etat"]["partiel"] is True
    assert lancer(tmp_path / "b", "--filtre", "type=suivi") == 0
    rapport, dossier = rapport_de(tmp_path / "b")
    assert rapport["etat"]["partiel"] is True and all(r["precedents"] for q in rapport["questions"] for r in q["resultats"])  # précédentes rejouées
    assert {q["type"] for q in rapport["questions"]} == {"suivi"}
    assert "(partiel)" in (dossier / "rapport.md").read_text(encoding="utf-8")
    assert lancer(tmp_path / "c", "--filtre", "id=Q001,Q002", "--filtre", "type=definition") == 0
    assert {q["id"] for q in rapport_de(tmp_path / "c")[0]["questions"]} <= {"Q001", "Q002"}


def test_repetitions_agregees_par_mediane_et_ecart(tmp_path):
    assert lancer(tmp_path, "--limite", "3", "--repetitions", "3") == 0
    rapport, _ = rapport_de(tmp_path)
    assert rapport["entete"]["options"]["repetitions"] == 3 and rapport["comptes"]["executions"] >= 9
    for q in rapport["questions"]:
        assert len(q["resultats"]) == 3
        durees = [r["duree_ms"] for r in q["resultats"]]
        assert q["agrege"]["duree_ms_mediane"] == pytest.approx(statistics.median(durees), abs=0.01)
        assert q["agrege"]["duree_ms_ecart"] == pytest.approx(statistics.pstdev(durees), abs=0.01)
        assert q["agrege"]["stable"] is True and q["agrege"]["repetitions"] == 3


def test_dry_run_n_appelle_rien_et_n_ecrit_rien(tmp_path, capsys):
    assert lancer(tmp_path, "--dry-run") == 0
    assert not list(tmp_path.iterdir())
    assert "essai à blanc" in capsys.readouterr().out


def test_determinisme_du_mode_simule(tmp_path):
    from evals.trace import empreinte_trace

    lancer(tmp_path / "a", "--limite", "12")
    lancer(tmp_path / "b", "--limite", "12")
    a, b = rapport_de(tmp_path / "a")[0], rapport_de(tmp_path / "b")[0]
    contenu = lambda r: [empreinte_trace(x["trace"]) for q in r["questions"] for x in q["resultats"]]  # noqa: E731
    assert contenu(a) == contenu(b) and a["entete"]["empreinte_jeu"] == b["entete"]["empreinte_jeu"]


# --------------------------------------------------------------------------- mode réel refusé, tarifs, estimation


@pytest.fixture
def reglages_reels(monkeypatch, faire_settings):
    def installer(**surcharges):
        reglages = faire_settings(**surcharges)
        monkeypatch.setattr("app.core.config.charger_configuration", lambda: reglages)
        return reglages

    return installer


def _reel(tmp_path, *options, tarifs=None):
    t = tarifs or tmp_path / "tarifs.yaml"
    return main(["executer", "--mode", "reel", "--sortie", str(tmp_path / "r"), "--tarifs", str(t), *options])


def _tarifs_complets(tmp_path, modeles) -> Path:
    chemin = tmp_path / "tarifs-complets.yaml"
    chemin.write_text(yaml.safe_dump({"modeles": {m: {"entree_par_million_usd": 1.0, "sortie_par_million_usd": 2.0} for m in modeles}}), encoding="utf-8")
    return chemin


def test_mode_reel_refuse_en_production(tmp_path, reglages_reels, capsys):
    reglages_reels(ENV="production", OPENAI_API_KEY="cle", MODELE_PRINCIPAL="m1", MODELE_PETIT="m2")
    assert _reel(tmp_path, "--plafond-usd", "5") == 2
    assert "ENV=production" in capsys.readouterr().err


def test_mode_reel_refuse_sans_tarif_sans_plafond_ou_sans_cle(tmp_path, reglages_reels, capsys):
    reglages = reglages_reels(ENV="test", OPENAI_API_KEY="cle-de-test", MODELE_PRINCIPAL="gros", MODELE_PETIT="petit")
    assert _reel(tmp_path, "--plafond-usd", "5") == 2
    erreur = capsys.readouterr().err
    assert "tarif manquant" in erreur and "gros" in erreur and "petit" in erreur and reglages.embedding_modele in erreur
    modeles = [reglages.modele_principal, reglages.modele_petit, reglages.embedding_modele]
    complets = _tarifs_complets(tmp_path, modeles)
    assert _reel(tmp_path, tarifs=complets) == 2  # plafond absent
    assert "plafond de coût absent" in capsys.readouterr().err
    reglages_reels(ENV="test", OPENAI_API_KEY="", MODELE_PRINCIPAL="gros", MODELE_PETIT="petit")
    assert _reel(tmp_path, "--plafond-usd", "5", tarifs=complets) == 2
    assert "OPENAI_API_KEY absente" in capsys.readouterr().err
    assert not (tmp_path / "r").exists()  # aucun appel, rien d'écrit


def test_mode_reel_dry_run_autorise_n_appelle_rien(tmp_path, reglages_reels, capsys, monkeypatch):
    reglages = reglages_reels(ENV="test", OPENAI_API_KEY="cle-de-test", MODELE_PRINCIPAL="gros", MODELE_PETIT="petit")
    complets = _tarifs_complets(tmp_path, [reglages.modele_principal, reglages.modele_petit, reglages.embedding_modele])
    monkeypatch.setattr("evals.lancement.ouvrir_pool_lecture_seule", lambda dsn: pytest.fail("la base ne doit pas être ouverte"))
    assert _reel(tmp_path, "--dry-run", "--limite", "5", "--plafond-usd", "5", tarifs=complets) == 0
    sortie = capsys.readouterr().out
    assert "Coût estimé : de" in sortie and "l'exécution réelle serait autorisée" in sortie


def test_mode_reel_refuse_si_l_estimation_depasse_deja_le_plafond(tmp_path, reglages_reels, capsys):
    reglages = reglages_reels(ENV="test", OPENAI_API_KEY="cle-de-test")
    complets = _tarifs_complets(tmp_path, [reglages.modele_principal, reglages.modele_petit, reglages.embedding_modele])
    assert _reel(tmp_path, "--dry-run", "--plafond-usd", "0.0001", tarifs=complets) == 2
    assert "dépasse déjà le plafond" in capsys.readouterr().err


def test_estimation_sans_tarif_puis_avec_tarif(tmp_path, capsys):
    questions = charger_questions()[:10]
    sans = estimer(questions, 1, {"principal": "a", "petit": "b", "embedding": "c"}, charger_tarifs(tmp_path / "absent.yaml"))
    assert sans["executions"] >= 10 and sans["cout_usd"] == [0.0, 0.0] and set(sans["appels"]) >= {"classification", "notation", "generation", "fondement"}
    chemin = _tarifs_complets(tmp_path, ["a", "b", "c"])
    avec = estimer(questions, 2, {"principal": "a", "petit": "b", "embedding": "c"}, charger_tarifs(chemin))
    assert avec["executions"] == 2 * sans["executions"] and 0 < avec["cout_usd"][0] < avec["cout_usd"][1]
    # Borne haute : chaque appel refait une fois, plus la reprise après un refus (une génération, deux contrôles) ; borne basse sans.
    from evals.cout import APPELS

    tarifs = charger_tarifs(chemin)
    noms = {"principal": "a", "petit": "b", "embedding": "c"}
    attendu_bas = sum(tarifs.cout(noms[r], b[0], b[2]) for r, b in APPELS.values())
    attendu_haut = sum(
        tarifs.cout(noms[r], b[1], b[3]) * 2 * {"generation": 2, "fondement": 3}.get(nom, 1) for nom, (r, b) in APPELS.items()
    )
    n = avec["executions"]
    assert avec["cout_usd"] == pytest.approx([n * attendu_bas, n * attendu_haut], abs=1e-4)


def test_tarifs_du_depot_non_renseignes_et_plafond_nul_par_defaut():
    # M5 (2026-11-25) : tarifs relevés sur la liste publique d'OpenRouter, un par modèle configuré, juge compris.
    assert set(charger_tarifs().modeles) == {"openai/gpt-6-luna", "openai/text-embedding-3-small", "mistralai/mistral-small-2603"}
    from evals.configuration import charger_configuration

    c = charger_configuration()
    assert c.plafond_usd is None and c.temperature == 0.0 and c.modele_juge is None


# --------------------------------------------------------------------------- reprise robuste


def test_reprise_rejoue_les_erreurs_d_execution_et_garde_leur_cout(tmp_path):
    pannes = {f"Q{n:03d}": {"panne": "fournisseur_ia"} for n in range(1, 5)}  # 4 sur 10 : 40 %
    assert lancer(tmp_path / "x", "--limite", "10", *scenario(tmp_path, **pannes)) == 1
    initial, dossier = rapport_de(tmp_path / "x")
    assert initial["comptes"]["erreur_execution"] == 4
    assert lancer(tmp_path / "x", "--limite", "10", "--reprendre", str(dossier)) == 0  # la panne est passée : scénario normal
    final, _ = rapport_de(tmp_path / "x")
    assert final["comptes"]["erreur_execution"] == 0 and final["comptes"]["evaluees"] == 10
    assert final["etat"]["reprise"]["executions_reprises"] == 6  # seuls les résultats valides sont repris
    rejouee = next(q for q in final["questions"] if q["id"] == "Q001")["resultats"][0]
    assert rejouee["statut_execution"] == "evalue" and rejouee["cout_anterieur_usd"] > 0


def test_json_de_reprise_corrompu_est_ignore_avec_avertissement(tmp_path, capsys):
    assert lancer(tmp_path / "x", "--limite", "4") == 0
    _, dossier = rapport_de(tmp_path / "x")
    fichier = dossier / "resultats" / "Q002-1.json"
    fichier.write_bytes(fichier.read_bytes()[:50])  # tronqué
    (dossier / "resultats" / "Q003-1.json").write_text("[]", encoding="utf-8")  # JSON valide mais incomplet
    assert lancer(tmp_path / "x", "--limite", "4", "--reprendre", str(dossier)) == 0  # jamais un traceback
    final, _ = rapport_de(tmp_path / "x")
    assert final["etat"]["reprise"]["executions_reprises"] == 2 and final["comptes"]["evaluees"] == 4
    assert sum("illisible" in a for a in final["alertes"]) == 2
    assert not list(dossier.rglob("*.tmp"))  # écritures atomiques : aucun fichier temporaire restant


def test_signature_de_reprise_inclut_configuration_corpus_et_temperature(tmp_path, capsys):
    assert lancer(tmp_path / "x", "--limite", "3") == 0
    _, dossier = rapport_de(tmp_path / "x")
    fichier = dossier / "lancement.json"
    signature = json.loads(fichier.read_text(encoding="utf-8"))
    assert {"empreinte_configuration", "empreinte_corpus", "temperature"} <= set(signature)
    for cle, valeur in (("empreinte_configuration", "autre"), ("empreinte_corpus", "autre"), ("temperature", 0.7)):
        fichier.write_text(json.dumps({**signature, cle: valeur}), encoding="utf-8")
        assert lancer(tmp_path / "x", "--limite", "3", "--reprendre", str(dossier)) == 2
        erreur = capsys.readouterr().err
        assert cle in erreur and "--forcer-reprise" in erreur
    assert lancer(tmp_path / "x", "--limite", "3", "--reprendre", str(dossier), "--forcer-reprise") == 0


def test_verrou_de_dossier_et_interruption_propre(tmp_path):
    assert lancer(tmp_path / "x", "--limite", "3") == 0
    _, dossier = rapport_de(tmp_path / "x")
    assert not (dossier / ".lock").exists()  # verrou retiré en fin d'exécution
    (dossier / ".lock").write_text("", encoding="utf-8")
    assert lancer(tmp_path / "x", "--limite", "3", "--reprendre", str(dossier)) == 2  # un autre lancement utilise ce dossier


def test_interruption_ecrit_un_etat_propre(tmp_path):
    import asyncio

    from evals.executer import Options, executer_jeu, selectionner
    from evals.cout import tarifs_simules
    from evals.rejeu import Rejeu
    from evals.simules import construire_simule

    simule = construire_simule()
    rejeu = Rejeu(simule.ports, MODELES_SIMULES, tarifs=tarifs_simules())
    original, appels = rejeu.rejouer, []

    async def interrompre(question, contexte=None):
        appels.append(question)
        if len(appels) == 3:
            raise KeyboardInterrupt  # Ctrl+C ou SIGTERM (converti en KeyboardInterrupt)
        return await original(question, contexte)

    rejeu.rejouer = interrompre
    selection = selectionner(charger_questions(), [], 5)
    execution = asyncio.run(executer_jeu(selection, rejeu, Options(), tarifs_simules(), tmp_path, simule.activer))
    assert execution.incomplet and execution.raison_arret == "interruption" and len(execution.resultats) == 2
    assert len(list((tmp_path / "resultats").glob("*.json"))) == 2


def test_dossier_de_sortie_exclusif_et_ignore_par_git_quel_que_soit_son_nom(tmp_path):
    sortie = tmp_path / "autre" / "sous"
    assert lancer(sortie, "--limite", "2") == 0 and main(["executer", "--sortie", str(sortie), "--limite", "2"]) == 0
    dossiers = sorted(d.name for d in sortie.iterdir() if d.is_dir())
    assert len(dossiers) == 2  # deux lancements dans la même seconde : suffixe, jamais d'écrasement

    def ignore(fichier: Path) -> bool:
        """Logique de .gitignore (motifs `*` et `!.gitignore` du dossier le plus proche)."""
        for dossier in fichier.parents:
            garde = dossier / ".gitignore"
            if garde.exists():
                lignes = garde.read_text(encoding="utf-8").splitlines()
                if fichier.name == ".gitignore" and "!.gitignore" in lignes:
                    return False
                if "*" in lignes:
                    return True
        return False

    fichiers = [f for f in sortie.rglob("*") if f.is_file()]
    assert fichiers and all(ignore(f) for f in fichiers if f.name != ".gitignore")
    assert (sortie / ".gitignore").exists() and all((d / ".gitignore").exists() for d in sortie.iterdir() if d.is_dir())


# --------------------------------------------------------------------------- production : environnement et base visée


def test_mode_simule_refuse_si_env_production_meme_avec_casse_et_blancs(tmp_path, monkeypatch):
    monkeypatch.setenv("ENV", " Production ")
    assert lancer(tmp_path, "--limite", "2") == 2 and not list(tmp_path.iterdir())


@pytest.mark.parametrize("dsn,attendu", [
    ("postgresql://u:secret@db.abcdprod.supabase.co:5432/postgres", True),
    ("postgresql://u:secret@DB.ABCDPROD.SUPABASE.CO/postgres", True),  # casse normalisée
    ("postgresql://postgres.abcdprod:secret@aws-0-eu.pooler.supabase.com:6543/postgres", True),  # pooler : référence dans l'utilisateur
    ("postgresql://u:secret@db.devproj.supabase.co/postgres", False),
    ("postgresql://u:secret@localhost/db", False),
])  # fmt: skip
def test_dsn_de_production_refuse_sans_afficher_le_mot_de_passe(faire_settings, dsn, attendu):
    from evals.executer import problemes_base

    reglages = faire_settings(SUPABASE_URL_PRODUCTION="https://AbcdProd.supabase.co")
    problemes = problemes_base(dsn, reglages)
    assert bool(problemes) is attendu and "secret" not in " ".join(problemes)


def test_mode_reel_refuse_une_base_de_production_meme_par_database_url(tmp_path, reglages_reels, capsys, monkeypatch):
    reglages = reglages_reels(ENV="test", OPENAI_API_KEY="cle-de-test", SUPABASE_URL_PRODUCTION="https://abcdprod.supabase.co")
    complets = _tarifs_complets(tmp_path, [reglages.modele_principal, reglages.modele_petit, reglages.embedding_modele])
    monkeypatch.setattr("evals.lancement.lire_empreinte_corpus", lambda dsn: pytest.fail("la base de production ne doit jamais être lue"))
    code = _reel(tmp_path, "--plafond-usd", "5", "--confirmer", "--database-url", "postgresql://u:secret@db.abcdprod.supabase.co/postgres", tarifs=complets)
    erreur = capsys.readouterr().err
    assert code == 2 and "production connue" in erreur and "secret" not in erreur


def test_mode_reel_exige_confirmer_et_affiche_hote_et_corpus(tmp_path, reglages_reels, capsys, monkeypatch):
    reglages = reglages_reels(ENV="test", OPENAI_API_KEY="cle-de-test")
    complets = _tarifs_complets(tmp_path, [reglages.modele_principal, reglages.modele_petit, reglages.embedding_modele])
    monkeypatch.setattr("evals.lancement.lire_empreinte_corpus", lambda dsn: "empreinte-du-corpus")
    monkeypatch.setattr("evals.lancement.ouvrir_pool_lecture_seule", lambda dsn: pytest.fail("aucun appel sans --confirmer"))
    code = _reel(tmp_path, "--limite", "3", "--plafond-usd", "5", "--database-url", "postgresql://u:secret@db.devproj.supabase.co/postgres", tarifs=complets)
    sortie = capsys.readouterr()
    assert code == 2 and "db.devproj.supabase.co" in sortie.out and "empreinte-du-corpus" in sortie.out
    assert "secret" not in sortie.out + sortie.err and "--confirmer" in sortie.err and not (tmp_path / "r").exists()
