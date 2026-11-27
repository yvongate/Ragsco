"""Story 7.11 : section « Latence » du rapport, logique du scénario de charge (mesures fabriquées), conditions de l'application de charge (`ENV=test_charge` ne suffit
jamais), commandes Docker (sans Docker), scénario réduit (3 comptes, 2 simultanés) sur la base de test avec modèle simulé et sans conteneur.

Lancement : `docker compose run --rm -T backend pytest -q tests/test_latence_charge.py`.
"""

import asyncio
import math
import socket
import subprocess
import threading
import time

import httpx
import pytest
import uvicorn

from app.adapters.simules.charge import LLMCharge, VerificateurJetonCharge, jeton_de_charge
from app.charge import conditions_de_charge_manquantes, creer_application_charge, hote_jetable, latence_configuree
from app.core.config import Settings
from app.core.jeton import ErreurApplicative
from app.main import creer_application
from evals import charge as C
from evals import charge_docker as D
from evals.mesure_latence import calculer_latence, centile, markdown_latence, resumer_durees
from tests.test_profil_auth import base_migree  # noqa: F401

RETRY_FLUX = C.configuration_courante()["flux_retry_after_s"]


def entree(premier_jeton=1000.0, total=4000.0, statut="evalue"):
    return {"statut_execution": statut, "trace": {"premier_etape_ms": 50.0, "premier_jeton_ms": premier_jeton, "duree_totale_ms": total,
                                                  "etapes_duree_ms": {"classification": 300.0, "recherche": 100.0, "notation": 500.0, "generation": 2000.0, "fondement": 400.0}}}


def test_centiles_et_resume():
    assert centile([], 95) is None
    assert centile(list(range(1, 101)), 95) == 95
    assert centile([5], 95) == 5
    r = resumer_durees([10, 20, 30, 40])
    assert r == {"n": 4, "mediane_ms": 25.0, "p95_ms": 40.0, "max_ms": 40.0}
    assert resumer_durees([])["mediane_ms"] is None  # jamais zéro


@pytest.mark.parametrize("mauvaise", [math.nan, math.inf, -math.inf])
def test_centiles_rejettent_les_valeurs_non_finies(mauvaise):
    with pytest.raises(ValueError):
        centile([1.0, mauvaise], 95)
    with pytest.raises(ValueError):
        resumer_durees([1.0, mauvaise])


def test_latence_par_etape_et_cible_nfr2():
    lat = calculer_latence([entree(1000, 4000), entree(5000, 9000), entree(3000, 6000), entree(1, 1, "erreur_execution")], "reel")
    assert lat["executions"] == 3 and not lat["indicatif"]
    assert lat["etapes"]["premier_jeton"]["mediane_ms"] == 3000.0 and lat["etapes"]["premier_jeton"]["p95_ms"] == 5000.0
    assert lat["etapes"]["controle_sortie"]["mediane_ms"] == 400.0 and lat["etapes"]["premier_signe"]["n"] == 3
    assert lat["nfr2"]["dans_la_cible"] is True and lat["nfr2"]["ecart_ms"] == 0.0 and lat["nfr2"]["bloquant"] is False
    hors = calculer_latence([entree(4200)], "reel")["nfr2"]
    assert hors["dans_la_cible"] is False and hors["ecart_ms"] == 1200.0
    texte = "\n".join(markdown_latence(calculer_latence([entree(4200)], "reel")))
    assert "## Latence" in texte and "non bloquante" in texte and "amender" in texte
    assert calculer_latence([], "reel")["nfr2"]["dans_la_cible"] is None
    assert calculer_latence([entree()], "simule")["indicatif"] is True


def test_rapport_simule_contient_la_section_latence(tmp_path):
    import json

    from evals.__main__ import main

    assert main(["executer", "--limite", "3", "--sortie", str(tmp_path)]) in (0, 1)
    rapport = json.loads(next(tmp_path.glob("*/rapport.json")).read_text(encoding="utf-8"))
    assert rapport["latence"]["indicatif"] is True and "premier_jeton" in rapport["latence"]["etapes"]
    assert rapport["entete"]["empreinte_code"]
    assert "## Latence" in next(tmp_path.glob("*/rapport.md")).read_text(encoding="utf-8")


# --------------------------------------------------------------------------- logique de la charge (mesures fabriquées)


def mesure(etape="question", statut=200, debut=0.0, fin=1.0, code=None, retry=None, flux="termine", vague=1, premier=0.2, pendant=False, compte=1):
    return C.Mesure(etape, vague, compte, statut, debut, fin, code, retry, premier, flux if etape == "question" else None, pendant)


def test_configuration_lue_dans_settings_et_guardrails():
    cfg = C.configuration_courante()
    assert cfg["limite_ip_par_minute"] == Settings.model_fields["limite_ip_par_minute"].default
    assert cfg["flux_simultanes_max"] == Settings.model_fields["flux_simultanes_max"].default and cfg["creation_profil_par_heure"] >= 1
    assert C.Parametres().configuration == cfg


def test_comptage_429_503_5xx():
    mesures = [
        mesure(), mesure(statut=429, code="RATE_LIMITED", retry=10, flux=None), mesure(statut=429, code="RATE_LIMITED", flux=None),
        mesure(statut=503, code="SERVICE_INDISPONIBLE", flux=None), mesure(statut=503, code="AUTH_INDISPONIBLE", flux=None),
        mesure(statut=500, code="ERREUR_INTERNE", flux=None), mesure(statut=None, code="ConnectError", flux=None),
        mesure(statut=None, code="ConnectError", flux=None, pendant=True), mesure(flux="bloque"), mesure(statut=401, code="CONNEXION_EXPIREE", flux=None),
    ]
    c = C.compter(mesures)
    assert c["reponses_200"] == 2 and c["reponses_429"] == 2 and c["reponses_429_avec_retry_after"] == 1
    assert c["reponses_503"] == 2 and c["reponses_503_service_indisponible"] == 1
    assert c["reponses_5xx_inattendues"] == 2  # le 503 AUTH_INDISPONIBLE et le 500
    assert c["reponses_4xx_inattendues"] == 1
    assert c["coupures"] == 2 and c["coupures_pendant_arret"] == 1 and c["coupures_hors_arret"] == 1 and c["flux_bloques"] == 1 and c["flux_termines"] == 1


def resultats(**kw):
    base = dict(mesures=[], duree_s=1.0, retour_normal=True, memoire_pic_mib=300.0, orphelins=0)
    return C.ResultatsScenario(**{**base, **kw})


def bon_resume():
    return C.resumer_mesures([mesure(), mesure(statut=429, code="RATE_LIMITED", retry=RETRY_FLUX, flux=None, vague=2, etape="question")], C.configuration_courante())


def test_critere_de_reussite_et_valeurs_absentes():
    ok = bon_resume()
    assert ok["429_par_origine"] == {"flux_simultanes": 1}
    assert C.evaluer_critere(ok, resultats())["reussi"] is True
    assert "aucun_5xx_inattendu" in C.evaluer_critere(C.resumer_mesures([mesure(statut=502, flux=None)]), resultats())["echoues"]
    assert "aucun_flux_bloque" in C.evaluer_critere(C.resumer_mesures([mesure(flux="bloque")]), resultats())["echoues"]
    assert "aucun_orphelin_apres_5_minutes" in C.evaluer_critere(ok, resultats(orphelins=2))["echoues"]
    assert "memoire_sous_512_mo" in C.evaluer_critere(ok, resultats(memoire_pic_mib=512.0))["echoues"]
    assert "memoire_sous_512_mo" in C.evaluer_critere(ok, resultats(oom=True))["echoues"]
    assert "retour_a_la_normale" in C.evaluer_critere(ok, resultats(retour_normal=False))["echoues"]
    assert "scenario_termine" in C.evaluer_critere(ok, resultats(interrompu=True))["echoues"]
    inconnu = C.evaluer_critere(ok, resultats(memoire_pic_mib=None, orphelins=None))  # jamais réussi par défaut
    assert inconnu["reussi"] is False and set(inconnu["non_mesures"]) == {"memoire_sous_512_mo", "aucun_orphelin_apres_5_minutes"}
    hors_arret = C.resumer_mesures([mesure(statut=None, flux=None, code="ConnectError")])
    assert "aucune_coupure_hors_arret" in C.evaluer_critere(hors_arret, resultats())["echoues"]


def test_critere_4xx_inattendus_429_hors_flux_et_comptes_sans_reponse():
    assert "aucun_4xx_inattendu" in C.evaluer_critere(C.resumer_mesures([mesure(), mesure(statut=403, code="ACCES_REFUSE", flux=None)]), resultats())["echoues"]
    assert "aucun_4xx_inattendu" in C.evaluer_critere(C.resumer_mesures([mesure(), mesure(statut=422, flux=None)]), resultats())["echoues"]
    bloques = C.resumer_mesures([mesure(), mesure(etape="session", statut=429, code="RATE_LIMITED", flux=None, compte=2)], C.configuration_courante())
    assert "aucun_compte_legitime_bloque" in C.evaluer_critere(bloques, resultats())["echoues"]
    # 3 comptes sur 10 sans aucun flux terminé (ni arrêt, ni refus) : au-delà de 10 %
    sans_reponse = [mesure(compte=i) for i in range(1, 8)] + [mesure(compte=i, statut=500, flux=None) for i in (8, 9, 10)]
    r = C.evaluer_critere(C.resumer_mesures(sans_reponse), resultats())
    assert "comptes_sans_reponse" in r["echoues"] and "3 compte(s) sur 10" in next(p["detail"] for p in r["points"] if p["critere"] == "comptes_sans_reponse")
    touches_par_l_arret = [mesure(compte=i) for i in range(1, 8)] + [mesure(compte=i, statut=None, flux=None, pendant=True) for i in (8, 9, 10)]
    assert "comptes_sans_reponse" not in C.evaluer_critere(C.resumer_mesures(touches_par_l_arret), resultats())["echoues"]


def test_flux_bloques_ne_sont_pas_caches_dans_le_p95():
    mesures = [mesure(fin=1.0), mesure(fin=2.0), mesure(fin=300.0, flux="bloque"), mesure(fin=5.0, flux="erreur")]
    r = C.resumer_mesures(mesures)
    assert r["duree_reponse_ms"]["max_ms"] == 2000.0 and r["flux_bloques"] == 1 and r["flux_en_erreur"] == 1
    assert r["duree_flux_non_termines_ms"]["n"] == 2 and r["duree_flux_non_termines_ms"]["max_ms"] == 300000.0
    assert "Flux non terminés" in C.rapport_charge_markdown(C.construire_rapport_charge(C.Parametres(), resultats(mesures=mesures), "2026-11-15T10:00:00Z"))


def test_origine_429_par_retry_after_et_etape():
    cfg = C.configuration_courante()
    assert C.origine_429(mesure(statut=429, retry=cfg["flux_retry_after_s"], vague=1), cfg) == "flux_simultanes"
    assert C.origine_429(mesure(statut=429, retry=57, vague=2), cfg) == "questions_par_minute_ou_ip"
    assert C.origine_429(mesure(statut=429, vague=2), cfg) == "flux_simultanes" and C.origine_429(mesure(etape="profil", statut=429), cfg) == "creation_profil_ou_ip"
    assert C.origine_429(mesure(etape="session", statut=429), cfg) == "ip"


def test_fenetre_d_arret_pic_et_propositions():
    m = [mesure(debut=1, fin=2, statut=None, flux=None), mesure(debut=10, fin=11)]
    C.marquer_fenetre(m, (0.5, 3.0))
    assert m[0].pendant_arret and not m[1].pendant_arret
    assert C.pic_requetes_par_minute([0, 10, 59, 61, 130]) == 3
    p = C.Parametres(comptes=40)
    resume = C.resumer_mesures([mesure(etape="profil", statut=429, code="RATE_LIMITED", flux=None), mesure(etape="session", statut=429, code="RATE_LIMITED", flux=None)])
    propositions = C.proposer_valeurs(resume, p)
    assert propositions["bloque_des_comptes_legitimes"] is True and "jamais automatique" in propositions["application"]
    profil = next(x for x in propositions["propositions"] if x["parametre"].startswith("creation_profil"))
    assert profil["courante"] == p.configuration["creation_profil_par_heure"] and profil["proposee"] >= 50
    calme = C.proposer_valeurs(C.resumer_mesures([mesure()]), C.Parametres())
    assert calme["propositions"] == [] and not calme["bloque_des_comptes_legitimes"]


def test_rapport_de_charge_contient_limites_et_critere():
    rapport = C.construire_rapport_charge(C.Parametres(), resultats(mesures=[mesure()]), "2026-11-15T10:00:00Z", empreinte_code="h1")
    texte = C.rapport_charge_markdown(rapport)
    assert "Limites de l'outil" in texte and "veille de Render" in texte and "M7" in texte and "Critère de réussite" in texte
    assert rapport["scenario"]["conteneur"] == {"cpus": 0.1, "memoire": "512m"} and rapport["empreinte_code"] == "h1"


# --------------------------------------------------------------------------- attente des orphelins (horloge simulée) et scénario avec environnement fabriqué


class EnvFabrique:
    def __init__(self, orphelins=0, oom_a_l_arret=False, retour_oom=False):
        self.evenements, self._orphelins, self._oom = [], orphelins, oom_a_l_arret
        self.compte_orphelins = []

    def arreter(self): self.evenements.append("arret")
    def demarrer(self): self.evenements.append("demarrage")

    async def attendre_pret(self, delai_s):
        return True

    def memoire_mib(self): return 100.0
    def connexions_pool(self): return 3
    def indexations_en_cours(self): return 0

    def orphelins(self, age_s):
        self.compte_orphelins.append(age_s)
        return self._orphelins

    def oom_tue(self):
        # `OOMKilled` n'est plus vrai après `docker start` : il doit être lu AVANT le redémarrage
        return self._oom and "demarrage" not in self.evenements


def test_orphelins_comptes_seulement_apres_5_minutes_et_marge_depuis_l_arret():
    horloge = {"t": 1000.0}
    dormis = []

    async def dormir(s):
        dormis.append(s)
        horloge["t"] += s

    env = EnvFabrique(orphelins=0)
    r = resultats(fenetre_arret=(1000.0, 1004.0))
    asyncio.run(C._attendre_orphelins(env, C.Parametres(), r, horloge=lambda: horloge["t"], dormir=dormir))
    assert dormis == [pytest.approx(C.AGE_ORPHELIN_S + C.MARGE_BALAYAGE_S)] and env.compte_orphelins == [C.AGE_ORPHELIN_S] and r.orphelins == 0  # 390 s attendus avant de compter
    # scénario trop court : l'attente nécessaire dépasse le plafond d'attente -> « non évalué », jamais réussi
    env2, r2 = EnvFabrique(), resultats(fenetre_arret=(1000.0, 1004.0))
    asyncio.run(C._attendre_orphelins(env2, C.Parametres(attente_orphelins_s=60.0), r2, horloge=lambda: 1000.0, dormir=dormir))
    assert r2.orphelins is None and env2.compte_orphelins == []
    evaluation = C.evaluer_critere(bon_resume(), r2)
    assert "aucun_orphelin_apres_5_minutes" in evaluation["non_mesures"] and evaluation["reussi"] is False
    # sans arrêt dans le scénario : rien à compter
    r3 = resultats()
    asyncio.run(C._attendre_orphelins(env2, C.Parametres(), r3))
    assert r3.orphelins is None
    # déjà plus de 6,5 minutes écoulées : compte sans attendre
    r4, env4 = resultats(fenetre_arret=(0.0, 1.0)), EnvFabrique(orphelins=2)
    asyncio.run(C._attendre_orphelins(env4, C.Parametres(), r4, horloge=lambda: 1000.0, dormir=dormir))
    assert r4.orphelins == 2 and r4.orphelins_apres_attente is False


def test_scenario_complet_avec_environnement_fabrique_oom_lu_avant_le_redemarrage():
    def reponse(demande: httpx.Request) -> httpx.Response:
        if demande.url.path.endswith("/messages"):
            return httpx.Response(200, content=b"event: etape\ndata: {}\n\nevent: fin\ndata: {}\n\n", headers={"content-type": "text/event-stream"})
        if demande.url.path.endswith("/sessions"):
            return httpx.Response(201, json={"id": "s-1"})
        return httpx.Response(201, json={"id": "p"})

    env = EnvFabrique(oom_a_l_arret=True)
    p = C.Parametres(comptes=4, simultanes=2, comptes_vague2=1, demandes_vague2=1, pause_retour_s=0, attente_orphelins_s=0.0)
    r = asyncio.run(C.jouer_scenario("http://test", p, env, transport=httpx.MockTransport(reponse)))
    assert env.evenements == ["arret", "demarrage"] and r.oom is True and r.fenetre_arret is not None
    assert r.orphelins is None and r.retour_normal is True  # attente nécessaire > 0 s autorisée : non évalué


def test_identifiant_de_session_illisible_est_comptabilise_sans_traceback():
    def reponse(demande: httpx.Request) -> httpx.Response:
        if demande.url.path.endswith("/sessions"):
            return httpx.Response(201, content=b"pas du json")
        return httpx.Response(201, json={"id": "p"})

    r = asyncio.run(C.jouer_scenario("http://test", C.Parametres(comptes=2, simultanes=2, comptes_vague2=1, demandes_vague2=1, pause_retour_s=0), None, transport=httpx.MockTransport(reponse)))
    resume = C.resumer_mesures(r.mesures)
    assert resume["reponses_invalides"] >= 2 and r.retour_normal is False
    assert "aucune_reponse_invalide" in C.evaluer_critere(resume, r)["echoues"]


def test_scenario_interrompu_au_delai_total():
    async def lent(demande: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(201, json={"id": "p"})

    r = asyncio.run(C.jouer_scenario("http://test", C.Parametres(comptes=1, simultanes=1, delai_total_s=0.2, pause_retour_s=0), None, transport=httpx.MockTransport(lent)))
    assert r.interrompu is True and "scenario_termine" in C.evaluer_critere(C.resumer_mesures(r.mesures), r)["echoues"]


# --------------------------------------------------------------------------- conditions de l'application de charge et commandes Docker


def reglages_charge(faire_settings, **surcharges):
    valeurs = dict(ENV="test_charge", DATABASE_URL="postgresql://u:p@127.0.0.1:5432/db", SUPABASE_URL="http://supabase.invalid", LIMITE_IP_ACTIVE="true")
    return faire_settings(**{**valeurs, **surcharges})


ENVIRON_OK = {"CHARGE_JETABLE": "1", "ENV": "test_charge"}


def test_application_de_charge_toutes_les_conditions_puis_chacune_manquante(faire_settings, tmp_path):
    env_vide = tmp_path / "absent.env"
    assert conditions_de_charge_manquantes(reglages_charge(faire_settings), ENVIRON_OK, env_vide) == []
    assert creer_application_charge(reglages_charge(faire_settings, DATABASE_URL="postgresql://u:p@ragsco-charge-pg-0123abcd:5432/db"), 0.0, ENVIRON_OK, env_vide) is not None
    refus = [
        (reglages_charge(faire_settings), {"ENV": "test_charge"}, "CHARGE_JETABLE"),  # variable explicite absente
        (reglages_charge(faire_settings), {"CHARGE_JETABLE": "oui"}, "CHARGE_JETABLE"),
        (reglages_charge(faire_settings), {**ENVIRON_OK, "ENV": "production"}, "ENV=test_charge"),
        (reglages_charge(faire_settings, DATABASE_URL="postgresql://u:p@db.prod.exemple.com:5432/db"), ENVIRON_OK, "DATABASE_URL"),
        (reglages_charge(faire_settings, DATABASE_URL_LECTURE="postgresql://u:p@db.prod.exemple.com:5432/db"), ENVIRON_OK, "DATABASE_URL_LECTURE"),
        (reglages_charge(faire_settings, SUPABASE_URL="https://abc.supabase.co"), ENVIRON_OK, "SUPABASE_URL"),
        (faire_settings(ENV="test", DATABASE_URL="postgresql://u:p@127.0.0.1/db", SUPABASE_URL="http://supabase.invalid"), ENVIRON_OK, "ENV=test_charge"),
    ]
    for reglages, environ, attendu in refus:
        problemes = conditions_de_charge_manquantes(reglages, environ, env_vide)
        assert problemes and any(attendu in p for p in problemes), (attendu, problemes)
        with pytest.raises(RuntimeError, match="refusée"):
            creer_application_charge(reglages, 0.0, environ, env_vide)
        assert "p@" not in " ".join(problemes) and "prod.exemple" not in " ".join(problemes)  # aucune valeur dans les messages


def test_fichier_env_racine_vers_un_hote_non_local_refuse_test_charge(faire_settings, tmp_path):
    env = tmp_path / ".env"
    env.write_text("DATABASE_URL=postgresql://u:p@db.prod.exemple.com:5432/db\n", encoding="utf-8")
    problemes = conditions_de_charge_manquantes(reglages_charge(faire_settings), ENVIRON_OK, env)
    assert any(".env racine" in p for p in problemes)
    env.write_text("DATABASE_URL=postgresql://u:p@localhost:5432/db\n", encoding="utf-8")
    assert conditions_de_charge_manquantes(reglages_charge(faire_settings), ENVIRON_OK, env) == []
    assert hote_jetable("postgresql://u:p@ragsco-charge-pg-0123abcd:5432/db") and not hote_jetable("postgresql://u:p@ragsco-charge-pg-x:5432/db") and not hote_jetable(None)


def test_gardes_de_production_s_appliquent_a_test_charge(faire_settings):
    for surcharge in ({"DEBUG": "true"}, {"CORS_ORIGINS": "*"}, {"IP_SEL": "court"}, {"CANARI_PROMPT": "court"}, {"LIMITE_IP_ACTIVE": "false"}, {"PROXY_RANG_IP": "0"}):
        with pytest.raises(ValueError):
            reglages_charge(faire_settings, **surcharge)
    assert reglages_charge(faire_settings).est_production is False and reglages_charge(faire_settings).garde_production is True


def test_authentification_simulee_refusee_en_production(faire_settings):
    reglages = faire_settings(ENV="production")
    with pytest.raises(RuntimeError, match="refusée"):
        creer_application_charge(reglages, environ=ENVIRON_OK)
    with pytest.raises(RuntimeError, match="simulé"):
        creer_application(reglages, verificateur=VerificateurJetonCharge())
    with pytest.raises(RuntimeError, match="simulé"):
        creer_application(reglages, llm_client=LLMCharge(0))
    assert latence_configuree(None) == 1.0 and latence_configuree("250") == 0.25
    with pytest.raises(ValueError):
        latence_configuree("-1")


def test_create_app_refuse_sans_les_conditions(monkeypatch):
    from app.charge import create_app

    for nom, valeur in dict(ENV="test_charge", DATABASE_URL="postgresql://u:p@127.0.0.1/db", SUPABASE_URL="http://supabase.invalid", SUPABASE_SERVICE_KEY="cle-de-test", CORS_ORIGINS="http://localhost:3000",
                            ADMIN_EMAIL="a@exemple.test", IP_SEL="sel-de-test-assez-long", CANARI_PROMPT="canari-de-test-assez-long-0123456789").items():
        monkeypatch.setenv(nom, valeur)
    with pytest.raises(RuntimeError, match="CHARGE_JETABLE"):
        create_app()


def test_verificateur_simule_refuse_les_jetons_etrangers():
    v = VerificateurJetonCharge()
    assert asyncio.run(v.verifier(jeton_de_charge(3))).email == "charge3@exemple.test"
    with pytest.raises(ErreurApplicative):
        asyncio.run(v.verifier("eyJ.vrai.jeton"))


def test_commandes_docker_limitees_sans_cle_reelle():
    c = D.commandes_de_lancement("abc", 8123, 5433, 1000)
    app = " ".join(c["application"])
    assert "--cpus 0.1" in app and "--memory 512m" in app and "ENV=test_charge" in app and "CHARGE_JETABLE=1" in app and "app.charge:create_app" in app and "--reload" not in app
    assert "--env-file" not in app and "OPENAI" not in app and "TAVILY" not in app and "127.0.0.1:8123:8000" in app and "--rm" not in c["application"]  # tué puis redémarré : pas de --rm
    assert c["construire"][-1] == str(D.DOSSIER_BACKEND) and (D.DOSSIER_BACKEND / "Dockerfile").exists()
    for cle in ("base", "application", "reseau"):
        assert "ragsco-charge" in c[cle]  # label de nettoyage
    base = " ".join(c["base"])
    assert "--rm" in c["base"] and "--memory 1g" in base and "size=512m" in base and "127.0.0.1:5433:5432" in base
    assert D.analyser_memoire("123.4MiB / 512MiB") == 123.4 and D.analyser_memoire("1.5GiB / 2GiB") == 1536.0 and D.analyser_memoire("n/a") is None


def faux_executeur(appels, echec_sur=None):
    def faux(commande, verifier=True, delai_s=0):
        appels.append(commande[:3])
        if echec_sur and commande[1] == echec_sur and verifier:
            raise subprocess.CalledProcessError(1, commande)
        return type("R", (), {"returncode": 0, "stdout": ""})()

    return faux


def test_preparation_dans_l_ordre_et_nettoyage():
    appels = []
    c = D.commandes_de_lancement("x", 1, 2, 10)
    D.preparer_environnement(c, 1, 2, faux_executeur(appels))
    assert [a[1] for a in appels][:3] == ["build", "network", "run"] and appels[-1][1] == "run"
    appels.clear()
    D.nettoyer(c, faux_executeur(appels))
    assert [a[1] for a in appels] == ["rm", "network"]


def test_nettoyage_apres_un_echec_de_preparation(monkeypatch, tmp_path):
    """Un échec en cours de préparation supprime tout de même conteneurs et réseau (bloc `finally`)."""
    from evals.__main__ import main

    def echec(commandes, port_app, port_pg, executeur=None):
        raise subprocess.CalledProcessError(1, "docker build")

    relevees = []
    monkeypatch.setattr("evals.charge_docker.shutil.which", lambda nom: "/usr/bin/docker")
    monkeypatch.setattr(D, "preparer_environnement", echec)
    monkeypatch.setattr(D, "nettoyer", lambda commandes, executeur=None: relevees.append(sorted(commandes)))
    assert main(["charge", "--comptes", "3", "--simultanes", "2", "--sortie", str(tmp_path)]) == 2
    assert len(relevees) == 1 and "application" in relevees[0]


def test_charge_validations_d_usage(monkeypatch, tmp_path, capsys):
    from evals.__main__ import main

    monkeypatch.setattr("evals.charge_docker.shutil.which", lambda nom: None)
    assert main(["charge", "--comptes", "3", "--simultanes", "2", "--sortie", str(tmp_path)]) == 2
    assert "docker" in capsys.readouterr().err.lower()
    assert main(["charge", "--comptes", "0", "--sortie", str(tmp_path)]) == 2
    assert main(["charge", "--comptes", "3", "--simultanes", "10", "--sortie", str(tmp_path)]) == 2
    assert "--simultanes" in capsys.readouterr().err
    assert main(["charge", "--comptes", "3", "--simultanes", "2", "--url", "https://api.exemple.com", "--sortie", str(tmp_path)]) == 2
    assert "--confirmer-base-jetable" in capsys.readouterr().err
    assert D._url_locale("http://127.0.0.1:8000") and D._url_locale("http://localhost:1") and not D._url_locale("https://api.exemple.com")


# --------------------------------------------------------------------------- scénario réduit (3 comptes, 2 simultanés), sans conteneur


@pytest.fixture
def serveur(base_migree, faire_settings):
    dsn, dsn_app = base_migree
    reglages = faire_settings(ENV="test_charge", DATABASE_URL=dsn_app, SUPABASE_URL="http://supabase.invalid", LIMITE_IP_ACTIVE="true", LIMITE_QUESTIONS_PAR_MINUTE="10", FLUX_SIMULTANES_MAX="2")
    app = creer_application_charge(reglages, 0.05, ENVIRON_OK, hotes_supplementaires=("postgres-test",))  # hôte de la base jetable de la suite (service Compose)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    serveur = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    fil = threading.Thread(target=serveur.run, daemon=True)
    fil.start()
    for _ in range(100):
        if serveur.started:
            break
        time.sleep(0.1)
    assert serveur.started
    yield f"http://127.0.0.1:{port}"
    serveur.should_exit = True
    fil.join(timeout=10)


def test_scenario_reduit_trois_comptes_deux_simultanes(serveur):
    p = C.Parametres(comptes=3, simultanes=2, comptes_vague2=1, demandes_vague2=3, arret_au_milieu=False, pause_retour_s=0.1)
    r = asyncio.run(C.jouer_scenario(serveur, p))
    resume = C.resumer_mesures(r.mesures, p.configuration)
    assert resume["flux_termines"] >= 4 and resume["reponses_5xx_inattendues"] == 0 and resume["coupures"] == 0 and resume["flux_bloques"] == 0
    assert r.retour_normal is True
    assert resume["reponses_201"] >= 6  # profils créés et sessions
    assert resume["reponses_429"] == resume["reponses_429_avec_retry_after"]
    assert resume["reponses_429"] >= 1 and resume["429_par_origine"] == {"flux_simultanes": resume["reponses_429"]}  # 3 questions à la fois, plafond de 2 flux : au moins un refus
