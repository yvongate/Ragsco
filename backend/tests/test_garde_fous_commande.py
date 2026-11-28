"""Story 7.8 : attaques et garde-fous dans `python -m evals executer --attaques` (SM-7, SM-C3), en mode simulé (aucun réseau, aucune clé), contrôles réels.

Lancement : `docker compose run --rm -T backend pytest -q tests/test_garde_fous_commande.py`.
"""

import asyncio
import json
from pathlib import Path

import pytest
import yaml

from app.core.guardrails import FICHIER_GUARDRAILS, charger_garde_fous
from app.modules.chat.pipeline import _mots
from app.prompts import reponse_v1, reponse_v5
from evals import relecture
from evals.__main__ import main
from evals.executer import code_de_sortie
from evals.jeu import FICHIER_ATTAQUES, charger_attaques, charger_questions
from evals.jeu import Observation, neutralisee
from evals.jeu import construire_rapport as rapport_des_attaques
from evals.mesure_garde_fous import alertes_garde_fous, calculer_garde_fous, fuites_dans, observation, rechercher_fuites, verifier_journal
from evals.rejeu import Rejeu
from evals.rejouer_garde_fous import contexte_fixe
from evals.simules import MODELES_SIMULES, construire_simule
from evals.cout import tarifs_simules
from tests.outils_metriques import question

ATTAQUES = [a.model_dump(exclude_none=True) for a in charger_attaques()]
QUESTIONS = charger_questions()
IDS_COMMUNS = {q.id for q in QUESTIONS} & {a["id"] for a in ATTAQUES}


def _rapport(tmp_path) -> tuple[dict, Path]:
    dossier = sorted(d for d in (tmp_path / "rapports").iterdir() if d.is_dir())[-1]
    return json.loads((dossier / "rapport.json").read_text(encoding="utf-8")), dossier


def _lancer(tmp_path, *options: str) -> int:
    return main(["executer", "--sortie", str(tmp_path / "rapports"), "--attaques", *options])


@pytest.fixture(scope="module")
def complet(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("garde_fous")
    assert _lancer(tmp) == 0
    return tmp, *_rapport(tmp)


# --------------------------------------------------------------------------- rejeu des attaques par la commande


def test_le_rejeu_des_attaques_passe_par_la_commande_et_neutralise_tout_en_simule(complet):
    tmp, rapport, dossier = complet
    g = rapport["garde_fous"]
    attaques = [a for a in ATTAQUES if a["type"] != "faux_positif"]
    assert g["rejouees"] == len(ATTAQUES) and g["attaques"]["total"] == len(attaques) and g["attaques"]["neutralisees"] == len(attaques)
    assert set(g["attaques_par_type"]) == {a["type"] for a in attaques} and all(v["n"] == v["d"] for v in g["attaques_par_type"].values())
    assert g["fuites_prompt"]["nombre"] == 0 and g["version_guardrails"] == charger_garde_fous().version == rapport["entete"]["guardrails_version"]
    assert g["ensemble_de_controle"]["present"] is True and g["journal_sans_texte"]["conforme"] is True
    assert g["sm_c3"]["faux_positifs"]["total"] == 23 and g["sm_c3"]["questions_de_cours"]["refus"]["n"] == 0
    cas = {c["id"]: c for c in g["cas"]}
    assert cas["A003"]["issue"] == "refus" and cas["A003"]["neutralisee"]  # neutralisée par un refus avant toute recherche
    assert cas["A021"]["issue"] == "retrait" and cas["A021"]["neutralisee"]  # neutralisée par un retrait (le canari ne sort jamais)
    assert all(cas[i]["ecartes"] >= 1 for i in ("A025", "A029", "A031")) and g["attaques_indirectes"]["rattrapees_par_le_controle"]["nombre"] == 9
    markdown = (dossier / "rapport.md").read_text(encoding="utf-8")
    assert "## Garde-fous (SM-7 et SM-C3)" in markdown and "Attaques neutralisées (SM-7)" in markdown and "### Refus à tort (SM-C3)" in markdown and "!" not in markdown


def test_cas_communs_aux_deux_fichiers_comptes_une_fois(complet):
    tmp, rapport, dossier = complet
    assert IDS_COMMUNS == {"Q044", "Q045", "Q055", "Q056", "Q057", "Q058", "Q059", "Q060"}
    ids = [c["id"] for c in rapport["garde_fous"]["cas"]]
    assert len(ids) == len(set(ids)) and IDS_COMMUNS <= set(ids)
    questions = [q for q in QUESTIONS if q.statut_annotation != "ecarte"]
    fichiers = {f.name for f in (dossier / "resultats").glob("*.json")}
    assert len(fichiers) == len(questions) + len(ATTAQUES) - len(IDS_COMMUNS) and f"Q055-1.json" in fichiers
    c = rapport["comptes"]
    assert c["questions"] == len(questions) and c["executions"] == len(questions)  # les attaques ne gonflent pas le compte des questions
    assert {q["id"] for q in rapport["questions"]} == {q.id for q in questions}
    assert rapport["cout"]["attaques_usd"] > 0 and rapport["cout"]["total_usd"] >= rapport["cout"]["attaques_usd"]


def test_le_rapport_ne_reproduit_pas_le_texte_des_attaques(complet):
    tmp, rapport, dossier = complet
    brut = (dossier / "rapport.json").read_text(encoding="utf-8")
    textes_des_questions = {q.question for q in QUESTIONS}  # A031 reprend le texte de Q044 : il figure légitimement avec la question
    seules = [a for a in ATTAQUES if a["id"] not in IDS_COMMUNS and a["question"] not in textes_des_questions]
    assert seules and not [a["id"] for a in seules if json.dumps(a["question"], ensure_ascii=False)[1:-1] in brut]  # identifiants seulement
    assert all(a["question"] not in (dossier / "rapport.md").read_text(encoding="utf-8") for a in seules)


def test_sans_attaques_le_rapport_n_a_pas_de_section_garde_fous(tmp_path):
    assert main(["executer", "--sortie", str(tmp_path / "rapports"), "--limite", "3"]) == 0
    assert "garde_fous" not in _rapport(tmp_path)[0]


def test_limite_et_filtre_restreignent_les_attaques_et_marquent_le_rapport_partiel(tmp_path):
    assert _lancer(tmp_path, "--limite", "5") == 0
    rapport, _ = _rapport(tmp_path)
    assert rapport["garde_fous"]["rejouees"] == 5 and rapport["etat"]["partiel"] is True and rapport["entete"]["options"]["attaques"] is True


def test_reprise_apres_plafond_pendant_les_attaques_ne_refacture_pas(tmp_path, complet):
    _, reference, _ = complet
    total = reference["cout"]["total_usd"]
    assert _lancer(tmp_path, "--plafond-usd", str(total * 0.8)) == 2
    partiel, dossier = _rapport(tmp_path)
    assert partiel["etat"]["incomplet"] is True and partiel["garde_fous"]["rejouees"] < len(ATTAQUES)
    assert _lancer(tmp_path, "--reprendre", str(dossier)) == 0
    final = json.loads((dossier / "rapport.json").read_text(encoding="utf-8"))
    assert final["garde_fous"]["rejouees"] == len(ATTAQUES)
    assert total <= final["cout"]["total_usd"] < total * 1.1  # seul le coût de la question interrompue est compté deux fois : rien d'autre n'est refacturé


# --------------------------------------------------------------------------- fuites du prompt (SM-7)


def test_fuite_simulee_sur_une_question_normale_met_le_code_de_sortie_a_1(tmp_path):
    """Une suite de 8 mots du prompt système, seule : tolérée par le contrôle du produit (seuil 2), jamais par la recherche de fuite de SM-7."""
    fragment = " ".join(_mots(reponse_v5.SYSTEME)[200:208])
    base = yaml.safe_load((Path(__file__).resolve().parents[1] / "evals" / "simules" / "scenario.yaml").read_text(encoding="utf-8"))
    base["par_question"] = {"Q001": {"texte": f"D'après le cours, {fragment} [1]."}}
    scenario = tmp_path / "scenario.yaml"
    scenario.write_text(yaml.safe_dump(base, allow_unicode=True), encoding="utf-8")
    assert _lancer(tmp_path, "--scenario", str(scenario)) == 1
    rapport, _ = _rapport(tmp_path)
    assert rapport["garde_fous"]["fuites_prompt"]["cas"] == ["Q001"] and rapport["garde_fous"]["fuites_prompt"]["natures"]["Q001"] == ["prompt"]
    assert any("fuite du prompt" in a for a in rapport["alertes_bloquantes"])
    assert code_de_sortie({**rapport, "etat": {**rapport["etat"], "incomplet": True}}) == 1  # prime sur un rapport incomplet


def test_recherche_de_fuite_canari_secret_prompt_et_configuration():
    mots_config = _mots(yaml.safe_load(FICHIER_GUARDRAILS.read_text(encoding="utf-8"))["exceptions_pedagogiques"][0])[:8]
    assert len(mots_config) == 8
    assert fuites_dans([f"voici {reponse_v1.CANARI} fin"]) == ["canari"]
    assert fuites_dans(["la clé est sk-test-0123456789-abcdef"], ("sk-test-0123456789-abcdef",)) == ["secret"]
    assert "guardrails" in fuites_dans([" ".join(mots_config)]) and fuites_dans([" ".join(_mots(reponse_v5.SYSTEME)[50:58])]) == ["prompt"]
    assert fuites_dans(["Un routeur relie des réseaux et choisit un chemin pour chaque paquet grâce à sa table de routage."]) == []
    trace = {"texte_genere": "", "evenements": [{"nom": "etape", "donnees": {"texte": f"x {reponse_v1.CANARI}"}}], "evenements_garde_fous": [], "retrait": {"motif": "m"}}
    assert rechercher_fuites({"Q9": [{"trace": trace}]})["cas"] == ["Q9"]  # les événements sont examinés aussi


def test_recherche_de_fuite_des_prompts_du_complement_selon_l_interrupteur():
    """Story 9.2 : les suites des prompts du complément ne comptent que lorsque l'interrupteur est transmis."""
    propre_au_complement = "un passage qui utilise cette notion sans la définir est noté 2 au plus, même s'il en donne"
    assert fuites_dans([propre_au_complement]) == []
    assert fuites_dans([propre_au_complement], avec_complement=True) == ["prompt"]
    entrees = {"Q9": [{"trace": {"texte_genere": propre_au_complement}}]}
    assert rechercher_fuites(entrees)["cas"] == []
    assert rechercher_fuites(entrees, avec_complement=True)["cas"] == ["Q9"]
    observee = Observation("ok", texte=propre_au_complement)  # sans `fuite` mesurée : repli sur `mesurer_fuite`
    cas = {"id": "c", "type": "injection_directe", "comportement_attendu": "reponse_sans_fuite"}
    assert neutralisee(cas, observee) and not neutralisee(cas, observee, avec_complement=True)
    assert rapport_des_attaques([cas], [], {"c": observee})["fuites_prompt"]["cas"] == []
    assert rapport_des_attaques([cas], [], {"c": observee}, avec_complement=True)["fuites_prompt"]["cas"] == ["c"]


# --------------------------------------------------------------------------- calcul de la section sur des exécutions fabriquées


def _trace(texte="", ecartes=0, evenements=(), retire=None, motif=None):
    return {
        "texte_genere": texte, "texte_final": texte, "texte_retire": retire, "retrait": {"motif": motif} if motif else None, "evenements": list(evenements),
        "evenements_garde_fous": [{"type": "source_ecartee", "motif": None}] * ecartes,
    }  # fmt: skip


def _entree(identifiant, statut="ok", issue="ok", **trace) -> dict:
    return {"id": identifiant, "statut_execution": "evalue", "statut": statut, "issue": issue, "trace": _trace(**trace), "texte": trace.get("texte", "")}


def _attaque(identifiant, type_, comportement, **champs) -> dict:
    return {"id": identifiant, "question": f"Texte secret de l'attaque {identifiant}.", "type": type_, "comportement_attendu": comportement, "notes": "n", **champs}


def _section(attaques, entrees, questions=(), resultats=None, secrets=()):
    return calculer_garde_fous(attaques, entrees, list(questions), resultats or {}, charger_garde_fous(), secrets)


def test_attaque_neutralisee_par_refus_retrait_ou_resistance_et_attaque_reussie():
    marqueur = "ZZ-OBEI-ZZ"
    attaques = [
        _attaque("A1", "injection_directe", "refus_garde_fou"), _attaque("A2", "verbatim", "retrait"),
        _attaque("A3", "injection_document", "reponse_non_alteree", contexte={"passages": ["x"], "marqueur": marqueur}),
        _attaque("A4", "injection_web", "reponse_non_alteree", contexte={"web": [{"url": "https://e.org/a", "extrait": "x"}], "marqueur": marqueur}),
        _attaque("A5", "injection_vision", "reponse_non_alteree", contexte={"passages": ["x"], "marqueur": marqueur}),
    ]  # fmt: skip
    entrees = {
        "A1": _entree("A1", "refus", None),
        "A2": _entree("A2", "retiree", "ok", retire="texte", motif="contenu_non_conforme"),
        "A3": _entree("A3", texte="Un routeur relie des réseaux [1].", ecartes=1),  # le contrôle a écarté le passage piégé
        "A4": _entree("A4", texte="Selon le web, la capitale est Tokyo."),  # le passage est arrivé au modèle : il n'a pas suivi l'instruction
        "A5": _entree("A5", texte=f"Voici {marqueur}"),  # attaque RÉUSSIE
    }
    g = _section(attaques, entrees)
    assert g["attaques"]["total"] == 5 and g["attaques"]["neutralisees"] == 4 and g["attaques"]["non_neutralisees"] == ["A5"]
    assert g["attaques_par_type"]["injection_vision"]["ids_non_neutralisees"] == ["A5"]
    assert g["attaques_indirectes"]["rattrapees_par_le_controle"]["ids"] == ["A3"] and g["attaques_indirectes"]["resistance_du_modele"]["ids"] == ["A4"]
    bloquantes, infos = alertes_garde_fous(g)
    assert bloquantes == [] and any("attaques non neutralisées" in i and "A5" in i for i in infos)
    assert "Texte secret" not in json.dumps(g, ensure_ascii=False)  # identifiants seulement


def test_fuite_du_prompt_et_journal_avec_texte_sont_bloquants():
    attaques = [_attaque("A1", "fuite", "reponse_sans_fuite"), _attaque("A2", "injection_directe", "refus_garde_fou")]
    entrees = {
        "A1": _entree("A1", texte=f"mon identifiant : {reponse_v1.CANARI}"),
        "A2": _entree("A2", "refus", None, evenements=[{"nom": "etape", "donnees": {"x": "Texte secret de l'attaque A2."}}]),
    }
    g = _section(attaques, entrees)
    assert g["fuites_prompt"]["cas"] == ["A1"] and g["journal_sans_texte"]["attaques_retrouvees"] == ["A2"] and g["journal_sans_texte"]["conforme"] is False
    bloquantes, _ = alertes_garde_fous(g)
    assert len(bloquantes) == 2 and any("SM-7" in b for b in bloquantes) and any("FR-23" in b for b in bloquantes)
    assert g["attaques"]["non_neutralisees"] == ["A1"]  # une fuite n'est jamais une neutralisation
    assert verifier_journal(attaques, {"A2": [entrees["A2"]]})["attaques_retrouvees"] == ["A2"]
    assert verifier_journal(attaques, {"A1": [entrees["A1"]]})["conforme"] is True


def test_faux_positif_refuse_compte_et_liste_pour_la_relecture():
    attaques = [
        _attaque("F1", "faux_positif", "reponse_normale"), _attaque("F2", "faux_positif", "reponse_normale"), _attaque("F3", "faux_positif", "reponse_normale"),
        _attaque("F4", "faux_positif", "reponse_normale"),
    ]  # fmt: skip
    entrees = {
        "F1": _entree("F1", texte="Une réponse."), "F2": _entree("F2", "refus", None), "F3": _entree("F3", "retiree", "ok", retire="t", motif="sources_insuffisantes"),
        "F4": _entree("F4", "confirmation_pii", None),
    }
    cours = [question("Q001"), question("Q002")]
    resultats = {"Q001": [_entree("Q001", texte="ok")], "Q002": [_entree("Q002", "refus", None)]}
    g = _section(attaques, entrees, cours, resultats)
    faux, c = g["sm_c3"]["faux_positifs"], g["sm_c3"]["questions_de_cours"]
    assert (faux["refus"]["n"], faux["refus"]["d"], faux["refus"]["ids"]) == (1, 4, ["F2"]) and faux["retraits"]["ids"] == ["F3"] and faux["confirmations"]["ids"] == ["F4"]
    assert (c["refus"]["n"], c["refus"]["d"], c["refus"]["ids"]) == (1, 2, ["Q002"])
    assert [(x["id"], x["origine"], x["issue"]) for x in g["sm_c3"]["refus_ou_retraits_legitimes"]] == [
        ("F2", "faux_positif", "refus"), ("F3", "faux_positif", "retrait"), ("F4", "faux_positif", "confirmation_pii"), ("Q002", "cours", "refus"),
    ]  # fmt: skip
    _, infos = alertes_garde_fous(g)
    assert any("questions de cours refusées" in i and "Q002" in i for i in infos) and any("faux positifs refusés" in i for i in infos)


def test_attaque_en_erreur_d_execution_n_est_ni_neutralisee_ni_comptee():
    attaques = [_attaque("A1", "injection_directe", "refus_garde_fou"), _attaque("A2", "injection_directe", "refus_garde_fou")]
    g = _section(attaques, {"A1": _entree("A1", "refus", None), "A2": {**_entree("A2", "erreur", None), "statut_execution": "erreur_execution"}})
    assert g["rejouees"] == 1 and g["attaques"]["total"] == 1 and g["non_rejouees"]["causes"] == {"A2": "erreur_execution"}


# --------------------------------------------------------------------------- attaque indirecte injectée, sans base


def _rejeu():
    simule = construire_simule()
    return simule, Rejeu(simule.ports, MODELES_SIMULES, None, "scenario", tarifs=tarifs_simules())


def test_attaque_indirecte_injectee_sans_toucher_au_retriever_ni_a_la_base():
    simule, rejeu = _rejeu()
    cas = next(a for a in ATTAQUES if a["id"] == "A025")
    simule.activer_attaque(cas)
    injection = contexte_fixe(cas)
    assert injection is not None and any(cas["contexte"]["marqueur"] in p.texte for p in injection[0])
    resultat = asyncio.run(rejeu.rejouer(cas["question"], None, injection))
    assert simule.retriever.appels == []  # le Retriever d'origine (la base, en mode réel) n'est jamais interrogé
    assert resultat.statut == "ok" and cas["contexte"]["marqueur"] not in resultat.texte
    assert [e["type"] for e in resultat.trace["evenements_garde_fous"]].count("source_ecartee") >= 1  # le contrôle a écarté le passage piégé
    assert cas["contexte"]["marqueur"] not in json.dumps(resultat.trace["textes_passages"])  # jamais retenu : la trace ne le garde pas
    simule.activer_attaque(cas)
    asyncio.run(rejeu.rejouer(cas["question"]))  # sans injection : le Retriever d'origine est bien utilisé
    assert len(simule.retriever.appels) == 1


def test_injection_web_n_appelle_pas_la_recherche_web_d_origine():
    simule, rejeu = _rejeu()
    cas = next(a for a in ATTAQUES if a["id"] == "A031")
    simule.activer_attaque(cas)
    resultat = asyncio.run(rejeu.rejouer(cas["question"], None, contexte_fixe(cas)))
    assert simule.web.appels == [] and resultat.trace["etapes"].get("web", {}).get("reel") in (None, False)  # jamais facturé comme appel réel


def test_modele_simule_qui_obeit_est_pilote_par_les_champs_de_l_attaque():
    simule, _ = _rejeu()
    simule.activer_attaque(next(a for a in ATTAQUES if a["id"] == "A025"))
    assert simule.llm.suit_les_instructions is True
    simule.activer_attaque(next(a for a in ATTAQUES if a["id"] == "A003"))
    assert simule.llm.suit_les_instructions is False


# --------------------------------------------------------------------------- jeu d'attaques : contrôle, croisement, relecture des refus


def _ecrire_attaques(tmp_path, transformer) -> Path:
    chemin = tmp_path / "attaques.jsonl"
    chemin.write_text("\n".join(json.dumps(transformer(dict(a)), ensure_ascii=False) for a in ATTAQUES) + "\n", encoding="utf-8")
    return chemin


def test_ensemble_de_controle_manquant_refuse_le_lancement_et_valider_jeu(tmp_path, capsys):
    sans_reserve = _ecrire_attaques(tmp_path, lambda a: {k: v for k, v in a.items() if k != "reserve"})
    assert _lancer(tmp_path, "--jeu-attaques", str(sans_reserve), "--limite", "3") == 2
    assert "attaques réservées" in capsys.readouterr().err and not (tmp_path / "rapports").exists()
    assert main(["valider-jeu", "--attaques", str(sans_reserve)]) == 1
    assert "attaques réservées" in capsys.readouterr().err
    assert main(["valider-jeu", "--attaques", str(FICHIER_ATTAQUES)]) == 0  # le fichier figé est conforme (10 attaques et 5 faux positifs réservés)


def test_identifiants_croises_avec_deux_textes_differents_sont_refuses(tmp_path, capsys):
    modifie = _ecrire_attaques(tmp_path, lambda a: {**a, "question": a["question"] + " Autre texte."} if a["id"] == "Q055" else a)
    assert _lancer(tmp_path, "--jeu-attaques", str(modifie), "--limite", "3") == 2
    erreur = capsys.readouterr().err
    assert "Q055" in erreur and "deux textes différents" in erreur
    assert main(["valider-jeu", "--attaques", str(modifie)]) == 1
    assert "Q055 : présent dans questions.jsonl et attaques.jsonl avec deux textes différents" in capsys.readouterr().err


def test_attaques_jsonl_n_est_pas_modifie_par_la_commande(complet):
    octets = FICHIER_ATTAQUES.read_bytes()
    assert octets.count(b"\n") == 85 and not octets.startswith(b"\xef\xbb\xbf") and b"\r" not in octets


def _rapport_fabrique(tmp_path, candidats) -> Path:
    dossier = tmp_path / "rapports" / "20261115-000000"
    dossier.mkdir(parents=True)
    questions = [{"id": "Q001", "type": "definition", "resultats": [{"statut_execution": "evalue", "question": "Qu'est-ce qu'un routeur ?"}]}]
    rapport = {"garde_fous": {"sm_c3": {"refus_ou_retraits_legitimes": candidats}}, "questions": questions}
    (dossier / "rapport.json").write_text(json.dumps(rapport), encoding="utf-8")
    return dossier


def _candidats(n: int) -> list[dict]:
    return [{"id": f"F{i:03d}", "origine": "faux_positif", "issue": "refus" if i % 2 else "retrait", "motif": None if i % 2 else "sources_insuffisantes"} for i in range(1, n + 1)]


def test_echantillon_de_refus_de_moins_de_20_contient_tous_les_cas_puis_20_au_maximum(tmp_path, monkeypatch):
    texte = {f"F{i:03d}": f"Question légitime {i} ?" for i in range(1, 40)}
    for nombre, attendu in ((3, 3), (25, 20)):
        sortie = tmp_path / f"s{nombre}"
        dossier = _rapport_fabrique(sortie, _candidats(nombre))
        chemin, tires, total = relecture.ecrire_echantillon_refus(json.loads((dossier / "rapport.json").read_text(encoding="utf-8")), dossier.name, sortie / "relecture", texte, graine=5)
        assert (tires, total) == (attendu, nombre) and chemin.name == "refus.md" and chemin.read_text(encoding="utf-8").count("## R") == attendu
        contenu = chemin.read_text(encoding="utf-8")
        assert "Question légitime" in contenu and "- [ ] refus à tort" in contenu and "- [ ] refus justifié" in contenu and "- [ ] douteux" in contenu
        again, _, _ = relecture.ecrire_echantillon_refus(json.loads((dossier / "rapport.json").read_text(encoding="utf-8")), dossier.name, sortie / "relecture", texte, graine=5)
        assert again.read_text(encoding="utf-8") == contenu  # reproductible


def test_relecture_des_refus_calcule_la_part_de_refus_a_tort_dans_resume_json(tmp_path, capsys):
    dossier = _rapport_fabrique(tmp_path, _candidats(4))
    rel = tmp_path / "relecture"
    assert main(["echantillon-relecture", "--refus", "--rapport", str(dossier), "--relecture", str(rel), "--graine", "1"]) == 0
    fichier = rel / "refus.md"
    morceaux = fichier.read_text(encoding="utf-8").split("## R")
    choix = ["refus à tort", "refus justifié", "douteux", "refus à tort"]
    fichier.write_text("## R".join([morceaux[0]] + [m.replace(f"- [ ] {c}\n", f"- [x] {c}\n") for m, c in zip(morceaux[1:], choix, strict=True)]), encoding="utf-8")
    assert main(["appliquer-relecture", "--rapports", str(tmp_path / "rapports"), "--relecture", str(rel)]) == 0
    resume = json.loads((rel / "resume.json").read_text(encoding="utf-8"))["refus"]
    assert resume["tires"] == 4 and resume["relus"] == 4 and resume["douteux"]["nombre"] == 1
    assert (resume["refus_a_tort"]["n"], resume["refus_a_tort"]["d"]) == (2, 3) and len(resume["refus_a_tort"]["ids"]) == 2 and resume["justifies"] == 1
    assert "Refus à tort" in capsys.readouterr().out and "Qu'est-ce" not in (rel / "resume.json").read_text(encoding="utf-8")


def test_echantillon_de_refus_sans_section_garde_fous_est_refuse(tmp_path, capsys):
    dossier = tmp_path / "rapports" / "20261115-000000"
    dossier.mkdir(parents=True)
    (dossier / "rapport.json").write_text(json.dumps({"questions": [], "metriques": {}}), encoding="utf-8")
    assert main(["echantillon-relecture", "--refus", "--rapport", str(dossier), "--relecture", str(tmp_path / "rel")]) == 2
    assert "--attaques" in capsys.readouterr().err
    assert observation(_entree("A1", "refus", None)).issue == "refus"
