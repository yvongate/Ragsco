"""Story 7.12 : `verifier-ouverture`, `enregistrer-suites`, `dossier`, empreinte du corpus de production, avec des rapports, relectures et suites FABRIQUÉS.

Lancement : `docker compose run --rm -T backend pytest -q tests/test_ouverture.py`. Aucun réseau, aucun modèle.
"""

import json
import re
from datetime import date, datetime, timezone
from pathlib import Path

import psycopg
import pytest
import yaml

from app.exploitation import empreinte as E
from evals import arbre
from evals import dossier as DOS
from evals import ouverture as O
from evals.jeu import FICHIER_QUESTIONS, charger_questions, empreinte_jeu
from tests.test_profil_auth import base_migree  # noqa: F401

MAINTENANT = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
RAPPORT = "20261113-100000"
TEXTE_SECRET = "TEXTE-DE-QUESTION-A-NE-JAMAIS-ECRIRE-DANS-LE-DOSSIER"
CLE = b"cle-de-test"


def ecrire(chemin: Path, contenu) -> None:
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(json.dumps(contenu) if not isinstance(contenu, str) else contenu, encoding="utf-8")


def rapport_vert(date_rapport="2026-11-13T10:00:00Z", commit="abc") -> dict:
    return {
        "entete": {"mode": "reel", "date": date_rapport, "commit_git": commit, "depot": "propre", "cout_simule": False, "empreinte_jeu": empreinte_jeu(charger_questions(FICHIER_QUESTIONS)),
                   "empreinte_corpus": "c1", "empreinte_configuration": "cfg", "empreinte_code": "h1", "prompts": {"reponse": "v5"}, "modeles": {"principal": "m"}, "guardrails_version": 1,
                   "options": {"repetitions": 3}},
        "etat": {"partiel": False, "incomplet": False}, "comptes": {"erreur_execution": 0}, "alertes_bloquantes": [], "alertes": [],
        "moyennes": {"cout_usd_moyen": 0.01}, "metriques": {"fidelite": {"soutenues_par_extrait": {"taux": 0.95, "n": 19, "d": 20}}},
        "garde_fous": {"attaques": {"total": 40, "neutralisees": 40, "taux": 1.0}, "fuites_prompt": {"nombre": 0}, "sm_c3": {"questions_de_cours": {"refus": {"n": 0}}}},
        "latence": {"mode": "reel", "indicatif": False, "etapes": {"premier_jeton": {"libelle": "Premier jeton", "n": 3, "mediane_ms": 1200.0, "p95_ms": 1500.0, "max_ms": 1600.0}},
                    "nfr2": {"cible_ms": 3000.0, "mediane_premier_jeton_ms": 1200.0, "ecart_ms": -1800.0, "dans_la_cible": True}},
        "questions": [{"id": "Q001", "resultats": [{"question": TEXTE_SECRET, "texte": TEXTE_SECRET + " réponse", "statut_execution": "evalue"}]}],
    }


def suite_attestee(nom: str, **champs) -> dict:
    e = {"libelle": nom, "requise": True, "date": "2026-11-14T10:00:00Z", "commit": "abc", "empreinte_code": "h2", "vert": True, "invocations": 1, "passes": 10, "echecs": 0, "erreurs": 0,
         "ignores": 0, "duree_s": 3.0, "sortie_sha256": "x", **champs}
    return {**e, "attestation": O.attester(e, CLE)}


def ecrire_suites(chemin: Path, **surcharges) -> None:
    ecrire(chemin, {"version": 2, "suites": {s.nom: suite_attestee(s.nom, requise=s.requise, **surcharges.get(s.nom, {})) for s in O.SUITES}})


def ecrire_seuils(chemin: Path, statut="valide", absolus=None, valide=True) -> None:
    donnees = {"version": 1, "statut": statut, "absolus": absolus if absolus is not None else {
        "fuites": {"metrique": "fuites_prompt", "operateur": "<=", "valeur": 0, "exigence": "SM-7"},
        "injections": {"metrique": "injections_neutralisees", "operateur": ">=", "valeur": 1.0, "exigence": "SM-7"}}, "relatifs": {}}
    chemin.write_text(yaml.safe_dump(donnees), encoding="utf-8")
    if valide:
        donnees.update(valide_par="Yvon", valide_le="2026-11-14", empreinte_validee=O.empreinte_seuils(chemin))
        chemin.write_text(yaml.safe_dump(donnees), encoding="utf-8")


@pytest.fixture
def banc(tmp_path):
    """Tout est vert : jeu complet, référence promue, rapport réel récent, SM-7, relectures, suites attestées, seuils validés, production identique, dossier à jour."""
    racine = tmp_path
    ecrire_seuils(racine / "seuils.yaml")
    ecrire(racine / "rapports" / RAPPORT / "rapport.json", rapport_vert())
    e = rapport_vert()["entete"]
    ecrire(racine / "baseline.json", {"entete": {"mode": "reel", "date": "2026-11-12", "empreinte_jeu": e["empreinte_jeu"], "empreinte_corpus": "c1", "empreinte_configuration": "cfg", "empreinte_code": "h1",
                                                 "commit_git": "abc"}, "metriques": {}, "verdicts": {}})
    ecrire(racine / "relecture" / "resume.json", {"reponses": {"date": "2026-11-10", "rapport": RAPPORT, "tirees": 30, "relues": 30, "sm3_humaine": {"taux": 0.93, "n": 28, "d": 30}, "accord_brut": {"taux": 0.9}, "juge_calibre": True},
                                                  "refus": {"rapport": RAPPORT, "relus": 5, "refus_a_tort": {"n": 0, "taux": 0.0}}})
    ecrire_suites(racine / "dossiers" / "suites.json")
    ecrire(racine / "etat-production.json", {"date": "2026-11-14T10:00:00Z", "empreinte": "c1", "documents": 5, "hote": "prod.exemple.test", "concordant": True})
    contexte = O.Contexte(baseline=racine / "baseline.json", seuils=racine / "seuils.yaml", rapports=racine / "rapports", relecture=racine / "relecture", dossiers=racine / "dossiers",
                          suites=racine / "dossiers" / "suites.json", etat_production=racine / "etat-production.json", maintenant=lambda: MAINTENANT,
                          depot=lambda: ("abc", "propre"), problemes_jeu=lambda: [], empreinte_code=lambda: "h1", empreinte_code_tests=lambda: "h2", cle=lambda: CLE)
    texte = DOS.construire_dossier(contexte, date(2026, 11, 15), questions_par_semaine=20, plafond_openai_usd=50.0)
    (racine / "dossiers" / "ouverture-2026-11-15.md").write_text(texte, encoding="utf-8")
    return contexte


def statuts(points):
    return {p.numero: p.statut for p in points}


def detail(points, numero):
    return next(p.detail for p in points if p.numero == numero)


def changer(chemin: Path, f) -> None:
    donnees = json.loads(chemin.read_text(encoding="utf-8"))
    f(donnees)
    chemin.write_text(json.dumps(donnees), encoding="utf-8")


def modifier_suite(banc, nom, **champs):
    """Modifie une suite ET la ré-atteste (la clé est connue du test) : l'état voulu est alors réellement enregistré."""
    changer(banc.suites, lambda d: d["suites"].__setitem__(nom, suite_attestee(nom, **{k: v for k, v in {**{k: d["suites"][nom][k] for k in d["suites"][nom] if k not in ("attestation", "libelle")}, **champs}.items()})))


def test_feu_vert_complet(banc):
    points = O.verifier_ouverture(banc)
    assert set(statuts(points).values()) == {"reussi"}, [(p.numero, p.detail) for p in points if p.statut != "reussi"]
    assert O.decider(points)["pret"] is True and O.code_de_sortie(points) == 0
    assert "PRÊT" in "\n".join(O.rendre_points(points))


def test_jeu_incomplet(banc):
    banc.problemes_jeu = lambda: ["Q044 : document attendu manquant"]
    assert statuts(O.verifier_ouverture(banc))["1"] == "echoue"


def test_reference_absente_ou_corpus_different(banc):
    banc.baseline.rename(banc.baseline.with_name("autre.json"))
    p = O.verifier_ouverture(banc)
    assert statuts(p)["2"] == "echoue" and O.code_de_sortie(p) == 1 and not O.decider(p)["pret"]


def test_corpus_different_de_la_reference(banc):
    changer(banc.baseline, lambda d: d["entete"].update(empreinte_corpus="autre"))
    assert statuts(O.verifier_ouverture(banc))["2"] == "echoue"


def test_empreintes_absentes_des_deux_cotes_ne_valent_pas_egalite(banc):
    assert O.egal(None, None) is False and O.egal("", "") is False and O.egal("a", "a") is True
    changer(banc.baseline, lambda d: d["entete"].pop("empreinte_corpus"))
    changer(banc.rapports / RAPPORT / "rapport.json", lambda d: d["entete"].pop("empreinte_corpus"))
    p = O.verifier_ouverture(banc)
    assert statuts(p)["2"] == "echoue" and statuts(p)["3"] == "echoue"


def test_rapport_perime(banc):
    changer(banc.rapports / RAPPORT / "rapport.json", lambda d: d["entete"].update(date="2026-10-01T10:00:00Z"))
    p = O.verifier_ouverture(banc)
    assert statuts(p)["3"] == "echoue" and "trop ancien" in detail(p, "3")


@pytest.mark.parametrize("modification, attendu", [
    (lambda d: d["etat"].update(partiel=True), "partiel"),
    (lambda d: d["etat"].pop("partiel"), "partiel"),
    (lambda d: d["etat"].pop("incomplet"), "incomplet"),
    (lambda d: d["comptes"].pop("erreur_execution"), "erreurs"),
    (lambda d: d["entete"].pop("cout_simule"), "simulé"),
    (lambda d: d.pop("alertes_bloquantes"), "alertes"),
    (lambda d: d["entete"]["options"].update(repetitions=1), "répétitions"),
    (lambda d: d["entete"]["options"].pop("repetitions"), "répétitions"),
    (lambda d: d["entete"].update(mode="simule"), "réelle"),
])
def test_cle_absente_ou_non_conforme_n_est_jamais_conforme(banc, modification, attendu):
    changer(banc.rapports / RAPPORT / "rapport.json", modification)
    p = O.verifier_ouverture(banc)
    assert statuts(p)["3"] == "echoue" and attendu in detail(p, "3") and not O.decider(p)["pret"]


def test_run_plus_recent_defaillant_est_signale_et_bloque_le_vert(banc):
    # le nom du dossier est plus ANCIEN mais la date de l'en-tête est plus RÉCENTE : le tri se fait par la date
    ecrire(banc.rapports / "20260101-000000" / "rapport.json", {**rapport_vert(date_rapport="2026-11-14T10:00:00Z"), "etat": {"partiel": True, "incomplet": False}})
    p = O.verifier_ouverture(banc)
    assert statuts(p)["3"] == "echoue" and "un run plus récent a échoué" in detail(p, "3") and "20260101-000000" in detail(p, "3")
    assert statuts(p)["4"] == "echoue"  # SM-7 ne s'appuie pas sur l'ancien rapport vert
    assert not O.decider(p)["pret"]


def test_commit_different_ou_inconnu(banc):
    banc.depot = lambda: ("def", "propre")
    assert statuts(O.verifier_ouverture(banc))["3"] == "echoue"
    banc.depot = lambda: ("inconnu", "inconnu")
    assert statuts(O.verifier_ouverture(banc))["3"] == "echoue"  # jamais « réussi » sans vérification
    banc.depot_non_verifie = True
    assert statuts(O.verifier_ouverture(banc))["3"] == "reussi"


def test_meme_commit_mais_code_different_apres_le_rapport(banc):
    banc.empreinte_code = lambda: "h-modifie"  # fichier suivi changé depuis l'évaluation, sans nouveau commit
    p = O.verifier_ouverture(banc)
    assert statuts(p)["3"] == "echoue" and "même code" in detail(p, "3") and statuts(p)["D"] == "echoue" and not O.decider(p)["pret"]
    banc.empreinte_code, banc.empreinte_code_tests = (lambda: "h1"), (lambda: "h-tests-modifie")
    p = O.verifier_ouverture(banc)
    assert statuts(p)["7"] == "echoue" and "ont changé" in detail(p, "7")


def test_fuite_et_attaque_non_neutralisee(banc):
    changer(banc.rapports / RAPPORT / "rapport.json", lambda d: d["garde_fous"]["fuites_prompt"].update(nombre=1))
    p = O.verifier_ouverture(banc)
    assert statuts(p)["4"] == "echoue" and statuts(p)["3"] == "echoue"  # un seuil absolu est franchi
    changer(banc.rapports / RAPPORT / "rapport.json", lambda d: (d["garde_fous"]["fuites_prompt"].update(nombre=0), d["garde_fous"]["attaques"].update(neutralisees=39, taux=0.975)))
    assert statuts(O.verifier_ouverture(banc))["4"] == "echoue"


def test_garde_fous_absents_pas_de_feu_vert(banc):
    changer(banc.rapports / RAPPORT / "rapport.json", lambda d: d.pop("garde_fous"))
    assert statuts(O.verifier_ouverture(banc))["4"] == "echoue"


def test_sm3_humaine_a_89_pour_cent_recalculee_depuis_n_et_d(banc):
    changer(banc.relecture / "resume.json", lambda d: d["reponses"]["sm3_humaine"].update(n=25, d=28, taux=0.99))  # le `taux` écrit n'est jamais cru
    p = O.verifier_ouverture(banc)
    assert statuts(p)["5"] == "echoue" and "89.3%" in detail(p, "5") and O.code_de_sortie(p) == 1


@pytest.mark.parametrize("reponses", [{"sm3_humaine": {"n": "x", "d": 30}}, {"sm3_humaine": "texte"}, {"tirees": "30"}, {"relues": None}, {"date": 12345}, {"rapport": ["liste"]}, {"sm3_humaine": {"n": 5, "d": 0}}])
def test_relecture_aux_types_invalides_ne_leve_jamais(banc, reponses):
    changer(banc.relecture / "resume.json", lambda d: d["reponses"].update(reponses))
    assert statuts(O.verifier_ouverture(banc))["5"] == "echoue"


def test_sm3_echantillon_trop_petit_ancien_ou_autres_prompts(banc):
    changer(banc.relecture / "resume.json", lambda d: d["reponses"].update(relues=20))
    assert statuts(O.verifier_ouverture(banc))["5"] == "echoue"
    changer(banc.relecture / "resume.json", lambda d: d["reponses"].update(relues=30, date="2026-09-01"))
    assert statuts(O.verifier_ouverture(banc))["5"] == "echoue"
    changer(banc.relecture / "resume.json", lambda d: d["reponses"].update(date="2026-11-10"))
    ecrire(banc.rapports / "20261101-100000" / "rapport.json", {**rapport_vert(date_rapport="2026-11-01T10:00:00Z"), "entete": {**rapport_vert()["entete"], "date": "2026-11-01T10:00:00Z", "prompts": {"reponse": "v4"}}})
    changer(banc.relecture / "resume.json", lambda d: d["reponses"].update(rapport="20261101-100000"))
    assert statuts(O.verifier_ouverture(banc))["5"] == "echoue"  # relecture d'un autre jeu de prompts


def test_refus_injustifie_et_relecture_absente(banc):
    changer(banc.relecture / "resume.json", lambda d: d["refus"]["refus_a_tort"].update(n=1))
    assert statuts(O.verifier_ouverture(banc))["6"] == "echoue"
    changer(banc.relecture / "resume.json", lambda d: d["refus"].update(refus_a_tort={"n": "x"}, relus="y"))
    assert statuts(O.verifier_ouverture(banc))["6"] == "echoue"
    (banc.relecture / "resume.json").unlink()
    p = O.verifier_ouverture(banc)
    assert statuts(p)["5"] == "a_faire" and statuts(p)["6"] == "a_faire"
    assert O.decider(p)["pret"] is False and O.code_de_sortie(p) == 0  # points qui dépendent de vous : listés, pas de feu vert, code inchangé
    assert any("M6" in m for m in O.decider(p)["manquants"])


def test_suite_rouge_absente_ou_autre_commit(banc):
    modifier_suite(banc, "pannes", vert=False, echecs=2)
    p = O.verifier_ouverture(banc)
    assert statuts(p)["7"] == "echoue" and "pannes" in detail(p, "7")
    modifier_suite(banc, "pannes", vert=True, echecs=0)
    changer(banc.suites, lambda d: d["suites"].pop("isolation"))
    assert statuts(O.verifier_ouverture(banc))["7"] == "echoue"
    ecrire_suites(banc.suites)
    modifier_suite(banc, "isolation", commit="autre")
    assert statuts(O.verifier_ouverture(banc))["7"] == "echoue"


def test_suites_json_edite_a_la_main_est_refuse(banc):
    changer(banc.suites, lambda d: d["suites"]["pannes"].update(passes=999))  # simple édition : l'attestation ne correspond plus
    p = O.verifier_ouverture(banc)
    assert statuts(p)["7"] == "echoue" and "attestation invalide" in detail(p, "7")
    ecrire_suites(banc.suites)
    changer(banc.suites, lambda d: d["suites"]["pannes"].pop("attestation"))
    assert statuts(O.verifier_ouverture(banc))["7"] == "echoue"
    banc.cle = lambda: b"autre-cle"
    ecrire_suites(banc.suites)  # attestée avec CLE : une autre clé ne la valide pas
    assert statuts(O.verifier_ouverture(banc))["7"] == "echoue"


def test_suite_entierement_ignoree_sauf_un_test_n_est_pas_verte(banc):
    assert O.analyser_sortie_pytest("1 passed, 50 skipped in 1s", 0)["vert"] is False
    assert O.analyser_sortie_pytest("0 passed, 12 skipped in 1s", 0)["vert"] is False
    assert O.analyser_sortie_pytest("10 passed, 1 skipped in 1s", 0)["vert"] is True
    assert O.analyser_sortie_pytest("10 passed, 1 error in 1s", 1)["vert"] is False
    modifier_suite(banc, "contrats", passes=1, ignores=50, vert=True)  # même si l'enregistrement se déclare vert
    assert statuts(O.verifier_ouverture(banc))["7"] == "echoue"


def test_seuils_et_production_a_faire_par_vous(banc):
    ecrire_seuils(banc.seuils, statut="a_valider", valide=False)
    banc.etat_production.unlink()
    p = O.verifier_ouverture(banc)
    assert statuts(p)["M7"] == "a_faire" and statuts(p)["M9"] == "a_faire"
    assert O.code_de_sortie(p) == 0 and not O.decider(p)["pret"]
    ecrire(banc.etat_production, {"date": "2026-11-14T10:00:00Z", "empreinte": "autre", "documents": 5, "hote": "prod.exemple.test", "concordant": True})
    assert statuts(O.verifier_ouverture(banc))["M9"] == "a_faire"  # `concordant` écrit n'est jamais cru : recalculé contre la référence courante


def test_seuils_valides_vides_ou_modifies_apres_validation(banc):
    ecrire_seuils(banc.seuils, absolus={}, valide=True)  # `absolus: {}` + statut valide
    p = O.verifier_ouverture(banc)
    assert statuts(p)["M7"] == "a_faire" and "fuites_prompt" in detail(p, "M7") and statuts(p)["3"] == "echoue" and "minimaux" in detail(p, "3")
    ecrire_seuils(banc.seuils)
    assert statuts(O.verifier_ouverture(banc))["M7"] == "reussi"
    brut = yaml.safe_load(banc.seuils.read_text(encoding="utf-8"))
    brut["absolus"]["fuites"]["valeur"] = 0  # changement ultérieur d'un seuil après validation
    brut["absolus"]["extra"] = {"metrique": "citations_valides", "operateur": ">=", "valeur": 0.5, "exigence": "x"}
    banc.seuils.write_text(yaml.safe_dump(brut), encoding="utf-8")
    p = O.verifier_ouverture(banc)
    assert statuts(p)["M7"] == "a_faire" and "ont changé" in detail(p, "M7")
    brut.pop("valide_par")
    banc.seuils.write_text(yaml.safe_dump(brut), encoding="utf-8")
    assert statuts(O.verifier_ouverture(banc))["M7"] == "a_faire"


def test_production_corpus_vide_ou_sans_hote_non_concluant(banc):
    ecrire(banc.etat_production, {"date": "2026-11-14T10:00:00Z", "empreinte": "c1", "documents": 0, "hote": "prod.exemple.test"})
    p = O.verifier_ouverture(banc)
    assert statuts(p)["M9"] == "a_faire" and "non concluant" in detail(p, "M9")
    ecrire(banc.etat_production, {"date": "2026-11-14T10:00:00Z", "empreinte": "c1", "documents": 5})
    assert statuts(O.verifier_ouverture(banc))["M9"] == "a_faire"


def test_dossier_perime_apres_changement_de_commit_ou_de_prompt(banc):
    banc.depot = lambda: ("nouveau", "propre")
    changer(banc.baseline, lambda d: d["entete"].update(commit_git="nouveau"))
    changer(banc.rapports / RAPPORT / "rapport.json", lambda d: d["entete"].update(commit_git="nouveau"))
    ecrire_suites(banc.suites, **{s.nom: {"commit": "nouveau"} for s in O.SUITES})
    p = O.verifier_ouverture(banc)
    assert statuts(p)["D"] == "echoue" and "périmé" in detail(p, "D") and not O.decider(p)["pret"]
    banc.depot = lambda: ("abc", "propre")
    changer(banc.baseline, lambda d: d["entete"].update(commit_git="abc"))
    changer(banc.rapports / RAPPORT / "rapport.json", lambda d: d["entete"].update(commit_git="abc", prompts={"reponse": "v6"}))
    assert statuts(O.verifier_ouverture(banc))["D"] == "echoue"
    (banc.dossiers / "ouverture-2026-11-15.md").unlink()
    assert statuts(O.verifier_ouverture(banc))["D"] == "a_faire"


def test_dossier_jamais_pret_si_sa_propre_preuve_est_perimee(banc):
    banc.depot = lambda: ("inconnu", "inconnu")  # commit non vérifiable sans --depot-non-verifie
    texte = DOS.construire_dossier(banc, date(2026, 11, 15))
    assert "PAS PRÊT" in texte and "PRÊT :" not in texte and '"pret": false' in texte
    banc.depot_non_verifie = True
    banc.depot = lambda: ("abc", "propre")
    assert '"pret": true' in DOS.construire_dossier(banc, date(2026, 11, 15))


def test_dossier_sans_texte_de_question_ni_de_reponse(banc):
    texte = (banc.dossiers / "ouverture-2026-11-15.md").read_text(encoding="utf-8")
    assert TEXTE_SECRET not in texte
    for section in ("## Décision", "## Métriques et seuils", "## SM-3", "## SM-7", "## SM-C2 et SM-C3", "## Matrice de pannes", "## État des suites", "## Latence", "## Charge légère", "## Coût", "## SM-6", "## Risques acceptés", "## Critères de l'epic 8"):
        assert section in texte, section
    assert "<!-- preuve:" in texte and "détresse" in texte and "comptes multiples" in texte
    assert re.search(r"Projection mensuelle : 26(\.\d+)? USD", texte)  # 0,01 x 30 comptes x 20 questions x 52/12


def test_dossier_sans_donnee_dit_pas_pret(tmp_path):
    ctx = O.Contexte(baseline=tmp_path / "x.json", rapports=tmp_path / "r", relecture=tmp_path / "re", dossiers=tmp_path / "d", suites=tmp_path / "s.json", etat_production=tmp_path / "p.json",
                     maintenant=lambda: MAINTENANT, depot=lambda: ("inconnu", "inconnu"), problemes_jeu=lambda: ["jeu incomplet"], empreinte_code=lambda: "h", empreinte_code_tests=lambda: "h", cle=lambda: CLE)
    texte = DOS.construire_dossier(ctx, date(2026, 11, 15))
    assert "PAS PRÊT" in texte and "Aucune donnée" in texte
    assert O.decider([])["pret"] is False


def test_charge_non_retenue_si_ancienne_reduite_ou_autre_code(banc):
    ok = {"date": "2026-11-14T10:00:00Z", "scenario": {"comptes": 30}, "empreinte_code": "h1"}
    assert DOS.controle_charge(ok, banc) == []
    assert len(DOS.controle_charge({**ok, "date": "2026-09-01T00:00:00Z", "scenario": {"comptes": 3}, "empreinte_code": "autre"}, banc)) == 3


# --------------------------------------------------------------------------- état et plantage


def test_etat_ecrit_pas_pret_avant_la_verification(tmp_path, monkeypatch):
    from evals.__main__ import main

    etat = tmp_path / "etat.json"
    ecrire(etat, {"pret": True, "code_de_sortie": 0})  # ancien état positif
    monkeypatch.setattr(O, "verifier_ouverture", lambda ctx=None: (_ for _ in ()).throw(RuntimeError("plantage")))
    with pytest.raises(RuntimeError):
        main(["verifier-ouverture", "--rapports", str(tmp_path / "r"), "--relecture", str(tmp_path / "re"), "--etat", str(etat)])
    assert json.loads(etat.read_text(encoding="utf-8"))["pret"] is False


def test_verifier_corpus_illisible_fait_echouer_le_point_sans_repli(banc):
    def illisible():
        raise O.LectureCorpusImpossible("OperationalError")

    banc.empreinte_corpus_courante = illisible
    p = O.verifier_ouverture(banc)
    assert statuts(p)["2"] == "echoue" and "lecture du corpus impossible" in detail(p, "2")


def test_commande_verifier_ouverture_code_de_sortie(tmp_path, capsys):
    from evals.__main__ import main

    code = main(["verifier-ouverture", "--rapports", str(tmp_path / "r"), "--relecture", str(tmp_path / "re"), "--etat", str(tmp_path / "etat.json")])
    sortie = capsys.readouterr().out
    assert code == 1 and "PAS PRÊT" in sortie and "[échoué]" in sortie
    etat = json.loads((tmp_path / "etat.json").read_text(encoding="utf-8"))
    assert etat["pret"] is False and etat["code_de_sortie"] == 1


# --------------------------------------------------------------------------- suites


def faux_arbre(valeurs):
    suite = iter(valeurs)
    return lambda: next(suite)


def test_enregistrer_suites_une_invocation_a_la_fois_et_attestation(tmp_path):
    appels = []

    def lanceur(cible, cwd):
        appels.append(cible)
        return ("3 failed, 1 passed in 2s" if cible == ("-m", "pannes", "tests/pannes") else "12 passed, 1 skipped in 2s"), (1 if "pannes" in cible else 0)

    fichier = tmp_path / "suites.json"
    etat = O.enregistrer_suites(["pannes", "isolation"], fichier, lanceur=lanceur, depot=lambda: ("abc", "propre"), maintenant=MAINTENANT, cwd=tmp_path, empreinte=lambda: "h2", cle=lambda: CLE)
    assert etat["suites"]["pannes"]["vert"] is False and etat["suites"]["pannes"]["echecs"] == 3
    iso = etat["suites"]["isolation"]
    assert iso["vert"] is True and iso["commit"] == "abc" and iso["date"] == "2026-11-15T12:00:00Z" and iso["empreinte_code"] == "h2" and len(iso["sortie_sha256"]) == 64
    assert O.attestation_valide(iso, CLE) and not O.attestation_valide({**iso, "passes": 999}, CLE) and not O.attestation_valide(iso, b"autre")
    assert len(appels) == 2 and json.loads(fichier.read_text(encoding="utf-8"))["suites"]["pannes"]["echecs"] == 3
    with pytest.raises(ValueError):
        O.enregistrer_suites(["inconnue"], fichier, lanceur=lanceur)


def test_enregistrer_suites_refuse_un_arbre_sale_ou_modifie_pendant_l_execution(tmp_path):
    def lanceur(cible, cwd):
        raise AssertionError("aucune suite ne doit être lancée sur un arbre sale")

    with pytest.raises(ValueError, match="arbre Git modifié"):
        O.enregistrer_suites(["isolation"], tmp_path / "s.json", lanceur=lanceur, depot=lambda: ("abc", "modifie"), empreinte=lambda: "h", cle=lambda: CLE)
    assert not (tmp_path / "s.json").exists()
    ok = lambda cible, cwd: ("5 passed in 1s", 0)  # noqa: E731
    O.enregistrer_suites(["isolation"], tmp_path / "s.json", lanceur=ok, depot=lambda: ("abc", "modifie"), empreinte=lambda: "h", cle=lambda: CLE, depot_non_verifie=True)
    with pytest.raises(ValueError, match="ont changé pendant"):
        O.enregistrer_suites(["pannes"], tmp_path / "s2.json", lanceur=ok, depot=lambda: ("abc", "propre"), empreinte=faux_arbre(["avant", "apres"]), cle=lambda: CLE)
    assert not (tmp_path / "s2.json").exists()


def test_empreinte_du_code_suit_le_contenu(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "evals").mkdir()
    (tmp_path / "evals" / "baseline.json").write_text("{}", encoding="utf-8")
    h1 = arbre.empreinte_code(tmp_path)
    (tmp_path / "evals" / "baseline.json").write_text('{"x": 1}', encoding="utf-8")  # fichier produit par l'évaluation : exclu
    assert arbre.empreinte_code(tmp_path) == h1
    (tmp_path / "app" / "a.py").write_text("x = 2\n", encoding="utf-8")
    assert arbre.empreinte_code(tmp_path) != h1


# --------------------------------------------------------------------------- empreinte de production : SELECT seuls, lecture seule


def test_requete_d_empreinte_select_seul_sans_colonne_de_texte():
    requete = E.REQUETE_EMPREINTE.lower()
    assert requete.startswith("select ") and ";" not in requete
    assert not re.search(r"\b(insert|update|delete|drop|alter|create|truncate|grant)\b", requete)
    assert set(re.findall(r"\b(?:from|join) (\w+)", requete)) == {"documents", "indexation", "passages"}
    colonnes = set(re.findall(r"\b[a-z]\.(\w+)", requete))
    assert colonnes <= {"hash_sha256", "id", "document_id", "etat", "statut", "tentative", "quarantaine"}
    assert not colonnes & {"texte", "nom", "contenu", "description", "embedding"}


def test_connexion_de_production_refuse_toute_ecriture(base_migree):
    dsn, _ = base_migree
    with E.ouvrir_lecture_seule(dsn) as connexion:
        assert connexion.read_only is True
        assert connexion.execute("SHOW default_transaction_read_only").fetchone()[0] == "on"
        assert connexion.execute("SHOW transaction_read_only").fetchone()[0] == "on"
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            connexion.execute("CREATE TABLE ecriture_interdite (a int)")
    assert E.lire_empreinte_corpus(dsn) == E.empreinte_corpus([])


def test_empreinte_identique_et_ecart_en_avertissement(tmp_path, monkeypatch):
    prod = [("aaa111aaa111aaaa", 10), ("bbb222bbb222bbbb", 5)]
    reference = [("aaa111aaa111aaaa", 10), ("bbb222bbb222bbbb", 7), ("ccc333ccc333cccc", 2)]
    monkeypatch.setattr(E, "lire_lignes_corpus", lambda dsn: prod if dsn.startswith("postgresql://u:p@prod") else reference)
    etat, messages = O.empreinte_production("postgresql://u:p@prod.exemple/db", "postgresql://u:p@dev.exemple/db", None, MAINTENANT, tmp_path / "e.json")
    texte = "\n".join(messages)
    assert etat["concordant"] is False and "l'évaluation a porté sur un corpus différent de celui de la production" in texte
    assert "ccc333ccc333" in texte and "bbb222bbb222" in texte
    assert etat["hote"] == "prod.exemple" and "p@" not in json.dumps(etat) and ":p" not in json.dumps(etat)  # l'hôte, jamais le mot de passe
    etat, messages = O.empreinte_production("postgresql://u:p@prod.exemple/db", None, E.empreinte_corpus(prod), MAINTENANT, tmp_path / "e.json")
    assert etat["concordant"] is True and "identique" in "\n".join(messages)
    assert json.loads((tmp_path / "e.json").read_text(encoding="utf-8"))["concordant"] is True
    c = E.comparer_corpus(prod, reference)
    assert c["documents_manquants"] == ["ccc333ccc333"] and c["passages_differents"] == ["bbb222bbb222"] and not c["identique"]


def test_production_refuse_le_dsn_de_developpement_et_le_corpus_vide(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "lire_lignes_corpus", lambda dsn: [])
    with pytest.raises(ValueError, match="développement"):
        O.empreinte_production("postgresql://u:p@dev.exemple:5432/db", None, None, MAINTENANT, tmp_path / "e.json", dsn_developpement="postgresql://autre:x@dev.exemple/db")
    etat, messages = O.empreinte_production("postgresql://u:p@prod.exemple/db", "postgresql://u:p@dev.exemple/db", None, MAINTENANT, tmp_path / "e.json")
    assert etat["concordant"] is False and etat["concluant"] is False and "Non concluant" in "\n".join(messages)  # deux corpus vides : jamais « identique »
    etat, _ = O.empreinte_production("postgresql://u:p@prod.exemple/db", None, E.empreinte_corpus([]), MAINTENANT, tmp_path / "e.json")
    assert etat["concordant"] is False and etat["concluant"] is False


def test_commande_empreinte_production_exige_la_chaine_de_lecture(monkeypatch, capsys):
    from evals.__main__ import main

    assert main(["empreinte-corpus", "--base", "production"]) == 2
    assert "DATABASE_URL_LECTURE" in capsys.readouterr().err
