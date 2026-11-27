"""Story 5.2 (backend) : limites de débit par compte, par IP et par flux simultané.

`compter` (compteur atomique de `guardrails`, propriétaire de `limites_debit`), limite par IP avant le jeton (middleware),
limite par minute par compte avant la classification, régénération sur le même compteur, rejeu d'un `client_message_id`
existant non compté, deux flux simultanés au plus, un seul événement par fenêtre et par clé, base indisponible = 503 (échec
fermé), `/health` ni compté ni refusé. Aucun appel réseau ; vraie base Postgres de test, rôle applicatif.

Les limites sont coupées ou relevées par défaut dans `conftest.py` ; chaque test les rétablit avec des valeurs basses.
"""

import asyncio
import json
import logging
import uuid
from types import SimpleNamespace

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.deps import creer_pool
from app.core.errors import ErreurApplicative
from app.main import creer_application
from app.modules.guardrails import service as guardrails_service
from app.modules.sessions import service as sessions_service
from app.ports.llm_client import Classification, LLMIndisponible
from tests.fakes.pipeline_reponse_faux import PipelineFaux
from tests.fakes.session_auth_faux import FauxSessionAuth
from tests.test_classification_refus import evenements_base  # noqa: F401
from tests.test_profil_auth import (  # noqa: F401  (fixtures réutilisées)
    IP_A,
    SEL,
    auth,
    base_migree,
    claims,
    cle_ec,
    cle_rsa,
    construire,
    lire,
)
from tests.test_recherche_generation import evenements_http, fabrique_reelle  # noqa: F401
from tests.test_reecriture_question import ECHANGE, reel, semer, total_messages  # noqa: F401
from tests.test_sessions_questions import (  # noqa: F401
    EMAIL_AUTRE,
    EMAIL_ETUDIANT,
    banc,
    creer,
    envoyer,
    fabrique,
    messages,
    profil_id,
)

IP_B = "198.51.100.9"
URL = "/api/v1/sessions"


@pytest.fixture(autouse=True)
def memoire_d_evenements_vierge():
    guardrails_service._evenements_vus.clear()
    yield
    guardrails_service._evenements_vus.clear()


def entetes_ip(ip: str) -> dict:
    return {"X-Forwarded-For": ip}


def cles(dsn) -> list[str]:
    return [ligne[0] for ligne in lire(dsn, "SELECT cle FROM limites_debit ORDER BY cle")]


def evenements(dsn) -> list[str]:
    return [t for t, _, _ in evenements_base(dsn)]


def compteur_du_compte(dsn) -> int | None:
    lignes = lire(dsn, "SELECT n FROM limites_debit WHERE cle LIKE 'compte_question:%%'")
    return lignes[0][0] if lignes else None


# --------------------------------------------------------------------------- compter : atomicité, fenêtre, clés


def executer_comptages(dsn_app, appels):
    """Joue `appels` (coroutines `f(connexion)`) en parallèle, chacun dans sa propre connexion et transaction."""

    async def un(pool, appel):
        async with pool.connection() as connexion:
            async with connexion.transaction():
                return await appel(connexion)

    async def tout():
        pool = creer_pool(dsn_app)
        await pool.open()
        try:
            return await asyncio.gather(*(un(pool, a) for a in appels))
        finally:
            await pool.close()

    return asyncio.run(tout())


def test_compter_renvoie_autorise_n_et_retry_after_et_ne_depasse_jamais_en_parallele(base_migree):
    dsn, dsn_app = base_migree
    appels = [lambda c: guardrails_service.compter(c, "compte_question", "un-compte", 10, 60, SEL) for _ in range(40)]
    resultats = executer_comptages(dsn_app, appels)
    assert sorted(r.n for r in resultats) == list(range(1, 41))  # l'incrément est atomique : aucune valeur perdue ni doublée
    assert sum(r.autorise for r in resultats) == 10  # jamais plus que la limite acceptée
    assert sum(r.premier_depassement for r in resultats) == 1  # un seul « limite + 1 »
    assert all(1 <= r.retry_after <= 60 for r in resultats)
    assert lire(dsn, "SELECT n FROM limites_debit") == [(40,)]


def test_retry_after_est_la_fin_de_la_fenetre_fixe_au_moins_1(base_migree):
    dsn, dsn_app = base_migree

    def une_fois():
        return executer_comptages(dsn_app, [lambda c: guardrails_service.compter(c, "ip", "1.2.3.4", 1, 60, SEL)])[0]

    premier = une_fois()
    assert premier.autorise and premier.retry_after in (59, 60)
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute("UPDATE limites_debit SET debut = now() - interval '50 seconds'")
    assert 9 <= une_fois().retry_after <= 10
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute("UPDATE limites_debit SET debut = now() - interval '59.9 seconds'")
    assert une_fois().retry_after == 1  # jamais moins de 1
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute("UPDATE limites_debit SET debut = now() - interval '2 minutes'")
    apres = une_fois()  # fenêtre échue : nouvelle fenêtre
    assert apres.n == 1 and apres.autorise and apres.retry_after in (59, 60)


def test_la_cle_porte_la_portee_est_hachee_et_jamais_partagee(base_migree):
    dsn, dsn_app = base_migree
    executer_comptages(
        dsn_app,
        [lambda c, p=p: guardrails_service.compter(c, p, "203.0.113.7", 5, 60, SEL) for p in ("ip", "ip_profil", "compte_question")],
    )
    assert [c.split(":")[0] for c in cles(dsn)] == ["compte_question", "ip", "ip_profil"]
    assert len(set(c.split(":")[1] for c in cles(dsn))) == 1  # même identifiant, même condensé, portées distinctes
    assert all("203.0.113.7" not in c for c in cles(dsn))
    with pytest.raises(ValueError):
        guardrails_service.cle_compteur("inconnue", "x", SEL)
    assert guardrails_service.cle_compteur("ip", "x", "sel-a") != guardrails_service.cle_compteur("ip", "x", "sel-b")


def test_toutes_les_valeurs_viennent_de_la_configuration(faire_settings):
    champs = Settings.model_fields
    assert (champs["limite_ip_par_minute"].default, champs["limite_questions_par_minute"].default) == (300, 10)  # valeurs initiales
    assert (champs["flux_simultanes_max"].default, champs["flux_simultanes_retry_after_secondes"].default) == (2, 10)
    assert champs["limite_ip_active"].default is True
    reglages = faire_settings(LIMITE_IP_PAR_MINUTE="7", LIMITE_QUESTIONS_PAR_MINUTE="4", FLUX_SIMULTANES_MAX="3")
    assert (reglages.limite_ip_par_minute, reglages.limite_questions_par_minute, reglages.flux_simultanes_max) == (7, 4, 3)
    assert reglages.limite_ip_active is False  # conftest : coupée pour les suites existantes
    assert faire_settings(ENV="production").limite_ip_active is True  # la production l'exige
    with pytest.raises(ValueError, match="LIMITE_IP_ACTIVE"):
        faire_settings(ENV="production", LIMITE_IP_ACTIVE="false", IP_SEL="un-sel-tres-long-pour-la-production")


# --------------------------------------------------------------------------- limite par IP, avant le jeton


def banc_ip(construire, limite=3, **plus):
    session = FauxSessionAuth()
    client, app = construire(session=session, LIMITE_IP_ACTIVE="true", LIMITE_IP_PAR_MINUTE=str(limite), **plus)
    return SimpleNamespace(client=client, app=app, session=session)


def test_limite_par_ip_429_au_dela_avec_retry_after_et_en_tete(construire, base_migree):
    banc = banc_ip(construire, limite=3)
    for _ in range(3):
        assert banc.client.get("/api/v1/me", headers=entetes_ip(IP_A)).status_code == 401  # comptées, jeton absent
    r = banc.client.get("/api/v1/me", headers=entetes_ip(IP_A))
    assert r.status_code == 429
    corps = r.json()
    assert corps["code"] == "RATE_LIMITED" and 1 <= corps["retry_after"] <= 60 and corps["request_id"]
    assert r.headers["retry-after"] == str(corps["retry_after"]) and r.headers["x-request-id"]
    assert banc.client.get("/api/v1/me", headers=entetes_ip(IP_B)).status_code == 401  # une autre IP n'est pas limitée


def test_la_limite_par_ip_s_applique_avant_le_jeton_et_avant_toute_lecture_de_session(construire, cle_ec, base_migree, monkeypatch):
    banc = banc_ip(construire, limite=1)
    appels: list[str] = []
    from app.modules.auth import service as auth_service

    original = auth_service.profil_existant

    async def espion(*args, **kwargs):
        appels.append("profil")
        return await original(*args, **kwargs)

    monkeypatch.setattr(auth_service, "profil_existant", espion)
    jeton = auth(cle_ec.signer(claims()))
    assert banc.client.get("/api/v1/me", headers={**jeton, **entetes_ip(IP_A)}).status_code in (200, 401, 403)  # 1re : comptée
    avant = (banc.session.appels, list(appels))
    for entetes in ({}, jeton, {"Authorization": "Bearer pas-un-jeton"}):
        r = banc.client.get("/api/v1/me", headers={**entetes, **entetes_ip(IP_A)})
        assert r.status_code == 429 and r.json()["code"] == "RATE_LIMITED"  # et non 401 : jamais d'examen du jeton
    assert (banc.session.appels, appels) == avant  # ni jeton, ni session Supabase, ni lecture du profil
    # Seule `limites_debit` (et le journal des événements) est écrite ou lue par une requête limitée.
    assert lire(base_migree[0], "SELECT count(*) FROM profils") == [(0,)]


def test_ip_du_seul_en_tete_du_proxy_de_confiance_et_hachee(construire, base_migree):
    banc = banc_ip(construire, limite=2, PROXY_RANG_IP="1")
    # Entrées de gauche fournies par le client : ignorées ; seule la dernière (ajoutée par le proxy) compte.
    for i in range(2):
        banc.client.get("/api/v1/me", headers={"X-Forwarded-For": f"10.0.0.{i}, {IP_A}"})
    assert banc.client.get("/api/v1/me", headers={"X-Forwarded-For": f"10.0.0.99, {IP_A}"}).status_code == 429
    toutes = json.dumps(lire(base_migree[0], "SELECT cle, n FROM limites_debit"))
    assert IP_A not in toutes and "10.0.0." not in toutes
    assert all(c.startswith("ip:") for c in cles(base_migree[0]))


def test_sans_proxy_de_confiance_ou_sans_en_tete_les_requetes_partagent_une_cle(construire, base_migree):
    banc = banc_ip(construire, limite=2, PROXY_RANG_IP="0")
    for ip in (IP_A, IP_B):
        banc.client.get("/api/v1/me", headers=entetes_ip(ip))  # l'en-tête est ignoré (rang 0)
    assert banc.client.get("/api/v1/me", headers=entetes_ip("203.0.113.1")).status_code == 429
    assert len(cles(base_migree[0])) == 1


def test_health_n_est_ni_compte_ni_refuse(construire, base_migree):
    banc = banc_ip(construire, limite=1)
    for _ in range(5):
        assert banc.client.get("/health", headers=entetes_ip(IP_A)).status_code == 200
    assert cles(base_migree[0]) == []  # pas même un compteur
    assert banc.client.get("/api/v1/me", headers=entetes_ip(IP_A)).status_code == 401
    assert banc.client.get("/api/v1/me", headers=entetes_ip(IP_A)).status_code == 429
    assert banc.client.get("/health", headers=entetes_ip(IP_A)).status_code == 200  # même IP déjà limitée


def test_un_seul_evenement_limite_ip_par_fenetre_et_par_cle(construire, base_migree):
    banc = banc_ip(construire, limite=2)
    for _ in range(12):
        banc.client.get("/api/v1/me", headers=entetes_ip(IP_A))
    assert evenements(base_migree[0]) == ["limite_ip"]  # une attaque ne fait pas croître la table à chaque requête
    for _ in range(3):
        banc.client.get("/api/v1/me", headers=entetes_ip(IP_B))
    assert evenements(base_migree[0]) == ["limite_ip", "limite_ip"]  # une autre clé : un autre événement
    # Nouvelle fenêtre : le compteur repart à 1 et un nouveau dépassement est de nouveau journalisé.
    with psycopg.connect(base_migree[0], autocommit=True) as admin:
        admin.execute("UPDATE limites_debit SET debut = now() - interval '2 minutes'")
    for _ in range(4):
        banc.client.get("/api/v1/me", headers=entetes_ip(IP_A))
    assert evenements(base_migree[0]).count("limite_ip") == 3


def test_base_des_limites_en_panne_503_service_indisponible_echec_ferme(faire_settings, caplog):
    class PoolEnPanne:
        def connection(self):
            raise psycopg.OperationalError("base injoignable")

    caplog.set_level(logging.DEBUG)
    reglages = faire_settings(LIMITE_IP_ACTIVE="true")
    with TestClient(creer_application(reglages, pool=PoolEnPanne()), raise_server_exceptions=False) as client:
        r = client.get("/api/v1/me", headers=entetes_ip(IP_A))
        assert r.status_code == 503 and r.json()["code"] == "SERVICE_INDISPONIBLE" and r.headers["retry-after"] == "5"
        assert "Compteur de débit indisponible : OperationalError" in caplog.text  # motif journalisé techniquement
        assert IP_A not in caplog.text


@pytest.mark.matrice("postgres.lent_5s")
def test_base_des_limites_lente_au_dela_de_5_secondes_503(faire_settings, monkeypatch):
    class Bloque:
        def connection(self):
            return self

        async def __aenter__(self):
            await asyncio.sleep(3600)

        async def __aexit__(self, *args):
            return None

    monkeypatch.setattr(guardrails_service, "DELAI_BASE_SECONDES", 0.05)
    reglages = faire_settings(LIMITE_IP_ACTIVE="true")
    with TestClient(creer_application(reglages, pool=Bloque()), raise_server_exceptions=False) as client:
        r = client.get("/api/v1/me", headers=entetes_ip(IP_A))
        assert r.status_code == 503 and r.json()["code"] == "SERVICE_INDISPONIBLE"


def test_limite_ip_hors_api_v1_n_est_pas_comptee(construire, base_migree):
    banc = banc_ip(construire, limite=1)
    assert banc.client.get("/docs", headers=entetes_ip(IP_A)).status_code in (200, 404)
    assert cles(base_migree[0]) == []


# --------------------------------------------------------------------------- limite par compte (par minute)


def banc_compte(fabrique, limite=3, **plus):
    banc = fabrique(LIMITE_QUESTIONS_PAR_MINUTE=str(limite), **plus)
    return banc


def question(banc, session_id, entetes=None, **plus):
    return envoyer(banc, session_id, entetes=entetes, **plus)


def test_limite_par_minute_429_avant_la_classification_aucun_message(fabrique):
    banc = banc_compte(fabrique, 3)
    session_id = creer(banc)
    for _ in range(3):
        assert question(banc, session_id).status_code == 200
    appels = len(banc.pipeline.appels_reecriture)
    avant = messages(banc.dsn, session_id)
    r = question(banc, session_id)
    assert r.status_code == 429 and r.headers["content-type"].startswith("application/json")
    corps = r.json()
    assert corps["code"] == "RATE_LIMITED" and 1 <= corps["retry_after"] <= 60
    assert r.headers["retry-after"] == str(corps["retry_after"])
    assert len(banc.pipeline.appels_reecriture) == appels  # la classification n'a PAS été appelée (doublure du petit modèle)
    assert messages(banc.dsn, session_id) == avant  # aucun message écrit
    assert evenements(banc.dsn) == ["limite_minute"]


def test_chaque_tentative_compte_meme_refusee_et_un_seul_evenement_par_fenetre(fabrique):
    banc = banc_compte(fabrique, 2)
    session_id = creer(banc)
    for _ in range(8):
        question(banc, session_id)
    assert compteur_du_compte(banc.dsn) == 8  # les refus comptent aussi
    assert evenements(banc.dsn) == ["limite_minute"]  # un événement par fenêtre et par clé


def test_les_refus_de_garde_fou_comptent_dans_la_limite(fabrique):
    banc = banc_compte(fabrique, 2)
    banc.pipeline.classification = Classification("injection", 3, False, "x")  # la classification a un coût : elle compte
    session_id = creer(banc)
    assert [question(banc, session_id).status_code for _ in range(3)] == [422, 422, 429]


def test_chaque_compte_a_son_compteur(fabrique):
    banc = banc_compte(fabrique, 1)
    session_a, session_b = creer(banc), creer(banc, banc.autre)
    assert question(banc, session_a).status_code == 200
    assert question(banc, session_a).status_code == 429
    assert question(banc, session_b, entetes=banc.autre).status_code == 200  # l'autre compte n'est pas touché


def test_nouvelle_fenetre_apres_la_minute(fabrique):
    banc = banc_compte(fabrique, 1)
    session_id = creer(banc)
    assert question(banc, session_id).status_code == 200 and question(banc, session_id).status_code == 429
    with psycopg.connect(banc.dsn, autocommit=True) as admin:
        admin.execute("UPDATE limites_debit SET debut = now() - interval '61 seconds'")
    assert question(banc, session_id).status_code == 200


def test_la_regeneration_consomme_le_meme_compteur(fabrique):
    banc = banc_compte(fabrique, 2)
    session_id = creer(banc)
    assert question(banc, session_id).status_code == 200  # compteur : 1
    assistant = messages(banc.dsn, session_id)[1][5]
    r = banc.client.post(f"{URL}/{session_id}/messages/{assistant}/regenerate", headers=banc.etudiant)
    assert r.status_code == 200 and compteur_du_compte(banc.dsn) == 2  # même clé, même compteur
    r = banc.client.post(f"{URL}/{session_id}/messages/{messages(banc.dsn, session_id)[-1][5]}/regenerate", headers=banc.etudiant)
    assert r.status_code == 429 and r.json()["code"] == "RATE_LIMITED"
    assert question(banc, session_id).status_code == 429
    assert evenements(banc.dsn) == ["limite_minute"]


def test_rejeu_d_un_client_message_id_existant_n_est_pas_compte(fabrique):
    banc = banc_compte(fabrique, 1)
    session_id = creer(banc)
    cmid = str(uuid.uuid4())
    assert question(banc, session_id, cmid=cmid).status_code == 200 and compteur_du_compte(banc.dsn) == 1
    for _ in range(5):  # réveil du serveur (story 3.13) : même identifiant, la Réponse `ok` est rejouée
        assert question(banc, session_id, cmid=cmid).status_code == 200
    assert compteur_du_compte(banc.dsn) == 1 and evenements(banc.dsn) == []
    assert question(banc, session_id).status_code == 429  # une VRAIE nouvelle question reste limitée


def test_rejeu_sans_message_existant_est_compte_comme_un_envoi(fabrique):
    banc = banc_compte(fabrique, 5)
    banc.pipeline.panne_reecriture = LLMIndisponible("hs")
    session_id = creer(banc)
    cmid = str(uuid.uuid4())
    assert question(banc, session_id, cmid=cmid).status_code == 503  # échec avant enregistrement : rien n'existe
    assert question(banc, session_id, cmid=cmid).status_code == 503
    assert compteur_du_compte(banc.dsn) == 2  # chaque tentative est un envoi
    assert total_messages(banc.dsn) == 0


def test_un_429_n_ecrit_ni_titre_ni_message(fabrique):
    banc = banc_compte(fabrique, 1)
    session_id = creer(banc)
    question(banc, session_id)
    titre = lire(banc.dsn, "SELECT titre FROM sessions WHERE id = %s", (session_id,))
    assert question(banc, session_id).status_code == 429
    assert lire(banc.dsn, "SELECT titre FROM sessions WHERE id = %s", (session_id,)) == titre
    assert len(messages(banc.dsn, session_id)) == 2


def test_limite_par_compte_avec_le_pipeline_reel_la_classification_n_est_pas_appelee(reel):
    banc = reel(None, LIMITE_QUESTIONS_PAR_MINUTE="1")
    session_id = creer(banc)
    evenements_http(envoyer(banc, session_id, "Qu'est-ce qu'un routeur ?"))
    appels = len(banc.llm.appels_reecriture)
    r = envoyer(banc, session_id, "Et un commutateur ?")
    assert r.status_code == 429 and len(banc.llm.appels_reecriture) == appels  # petit modèle simulé non appelé
    assert banc.llm.appels_flux and len(banc.llm.appels_flux) == 1


def test_base_en_panne_pour_la_limite_par_compte_503_sans_classification_ni_message(fabrique, monkeypatch):
    banc = banc_compte(fabrique, 5)
    session_id = creer(banc)

    async def panne(*_args, **_kwargs):
        raise psycopg.OperationalError("base des limites en panne")

    monkeypatch.setattr("app.modules.guardrails.repository.incrementer_compteur", panne)
    r = question(banc, session_id)
    assert r.status_code == 503 and r.json()["code"] == "SERVICE_INDISPONIBLE"  # jamais « autorisé par défaut »
    assert banc.pipeline.appels_reecriture == [] and messages(banc.dsn, session_id) == []


# --------------------------------------------------------------------------- flux simultanés


def semer_generation(dsn, email, age_secondes: float = 0.0, titre=None) -> uuid.UUID:
    """Une Session du propriétaire avec une Réponse `en_generation` créée il y a `age_secondes`."""
    session_id = semer(dsn, email, [("utilisateur", "question", "ok")], titre)
    with psycopg.connect(dsn, autocommit=True) as c:
        question_id = c.execute("SELECT id FROM messages WHERE session_id = %s", (session_id,)).fetchone()[0]
        return c.execute(
            "INSERT INTO messages (session_id, role, statut, message_utilisateur_id, cree_le) "
            "VALUES (%s, 'assistant', 'en_generation', %s, now() - make_interval(secs => %s)) RETURNING id",
            (session_id, question_id, age_secondes),
        ).fetchone()[0]


def flux_en_cours(dsn, email):
    return lire(
        dsn,
        "SELECT count(*) FROM messages m JOIN sessions s ON s.id = m.session_id "
        "WHERE s.proprietaire_id = %s AND m.statut = 'en_generation'",
        (profil_id(dsn, email),),
    )[0][0]


def test_troisieme_flux_refuse_429_puis_libere_apres_la_fin_d_un_flux(fabrique):
    banc = fabrique(FLUX_SIMULTANES_MAX="2")
    premier, second = semer_generation(banc.dsn, EMAIL_ETUDIANT), semer_generation(banc.dsn, EMAIL_ETUDIANT)
    session_id = creer(banc)
    avant = total_messages(banc.dsn)
    r = question(banc, session_id)
    assert r.status_code == 429
    assert r.json()["code"] == "RATE_LIMITED" and r.json()["retry_after"] == 10 and r.headers["retry-after"] == "10"
    assert total_messages(banc.dsn) == avant and banc.pipeline.appels_reecriture == []  # avant la classification
    assert evenements(banc.dsn) == ["limite_minute"]
    question(banc, session_id)
    assert evenements(banc.dsn) == ["limite_minute"]  # un seul événement par fenêtre
    # Un flux se termine (le message quitte `en_generation`) : sa place est libérée immédiatement.
    with psycopg.connect(banc.dsn, autocommit=True) as admin:
        admin.execute("UPDATE messages SET statut = 'ok' WHERE id = %s", (premier,))
    assert question(banc, session_id).status_code == 200
    assert second  # le second flux est toujours en cours : un seul flux libre


@pytest.mark.parametrize("statut", ["interrompue", "erreur", "ok", "retiree"])
def test_un_flux_interrompu_ou_en_erreur_libere_sa_place(fabrique, statut):
    banc = fabrique(FLUX_SIMULTANES_MAX="2")
    premier = semer_generation(banc.dsn, EMAIL_ETUDIANT)
    semer_generation(banc.dsn, EMAIL_ETUDIANT)
    session_id = creer(banc)
    assert question(banc, session_id).status_code == 429
    with psycopg.connect(banc.dsn, autocommit=True) as admin:
        admin.execute("UPDATE messages SET statut = %s WHERE id = %s", (statut, premier))
    assert question(banc, session_id).status_code == 200


def test_un_message_en_generation_abandonne_depuis_plus_de_5_minutes_ne_bloque_jamais(fabrique):
    banc = fabrique(FLUX_SIMULTANES_MAX="2")
    delai = banc.app.state.settings.generation_orpheline_secondes
    semer_generation(banc.dsn, EMAIL_ETUDIANT, age_secondes=delai + 120)  # abandonné
    semer_generation(banc.dsn, EMAIL_ETUDIANT, age_secondes=delai + 600)  # abandonné
    semer_generation(banc.dsn, EMAIL_ETUDIANT)  # un seul flux réellement en cours
    session_id = creer(banc)
    assert flux_en_cours(banc.dsn, EMAIL_ETUDIANT) == 3
    assert question(banc, session_id).status_code == 200  # 1 flux compté < 2 : aucun blocage


def test_les_flux_d_un_autre_compte_ne_comptent_pas(fabrique):
    banc = fabrique(FLUX_SIMULTANES_MAX="2")
    for _ in range(3):
        semer_generation(banc.dsn, EMAIL_AUTRE)
    assert question(banc, creer(banc)).status_code == 200


def test_la_regeneration_est_aussi_limitee_par_les_flux_simultanes(fabrique):
    banc = fabrique(FLUX_SIMULTANES_MAX="2")
    session_id = creer(banc)
    assert question(banc, session_id).status_code == 200
    assistant = messages(banc.dsn, session_id)[1][5]
    semer_generation(banc.dsn, EMAIL_ETUDIANT)
    semer_generation(banc.dsn, EMAIL_ETUDIANT)
    r = banc.client.post(f"{URL}/{session_id}/messages/{assistant}/regenerate", headers=banc.etudiant)
    assert r.status_code == 429 and r.json()["retry_after"] == 10


def test_compter_generations_en_cours_par_sessions_service_seulement(fabrique):
    banc = fabrique()
    semer_generation(banc.dsn, EMAIL_ETUDIANT, age_secondes=5)
    semer_generation(banc.dsn, EMAIL_ETUDIANT, age_secondes=100000)
    semer_generation(banc.dsn, EMAIL_AUTRE)

    async def compter(email):
        async with banc.app.state.pool.connection() as connexion:
            return await sessions_service.compter_generations_en_cours(connexion, profil_id(banc.dsn, email), 360.0)

    assert asyncio.run(compter(EMAIL_ETUDIANT)) == 1 and asyncio.run(compter(EMAIL_AUTRE)) == 1
    import inspect

    from app.modules.guardrails import repository, service

    texte = (inspect.getsource(repository) + inspect.getsource(service)).lower()
    assert "from messages" not in texte and "join messages" not in texte and "sessions.repository" not in texte  # AR-3


def test_base_en_panne_pour_le_comptage_des_flux_503(fabrique, monkeypatch):
    banc = fabrique(FLUX_SIMULTANES_MAX="2")

    async def panne(*_args, **_kwargs):
        raise psycopg.OperationalError("panne")

    monkeypatch.setattr(sessions_service, "compter_generations_en_cours", panne)
    r = question(banc, creer(banc))
    assert r.status_code == 503 and r.json()["code"] == "SERVICE_INDISPONIBLE"


# --------------------------------------------------------------------------- création de profil (story 1.4) : journal `limite_ip`


def test_creation_de_profil_refusee_journalise_limite_ip_une_fois_par_fenetre(construire, cle_ec, base_migree):
    from app.core.guardrails import LimiteDebit

    client, app = construire()
    app.state.limite_creation_profil = LimiteDebit(1, 3600)
    en_tete = {**auth(cle_ec.signer(claims())), **entetes_ip(IP_A)}
    assert client.post("/api/v1/me", headers=en_tete).status_code == 201
    for _ in range(5):
        r = client.post("/api/v1/me", headers={**auth(cle_ec.signer(claims())), **entetes_ip(IP_A)})
        assert r.status_code == 429 and r.json()["code"] == "RATE_LIMITED"
    assert evenements(base_migree[0]) == ["limite_ip"]  # une seule ligne pour la fenêtre et la clé
    assert lire(base_migree[0], "SELECT count(*) FROM profils") == [(1,)]  # comportement de la story 1.4 inchangé
    assert [c.split(":")[0] for c in cles(base_migree[0])] == ["ip_profil"]


# --------------------------------------------------------------------------- aucune adresse IP ni identifiant de compte en clair


def test_aucune_ligne_ne_contient_une_ip_ou_un_identifiant_de_compte_en_clair(fabrique, construire, base_migree):
    banc = fabrique(LIMITE_QUESTIONS_PAR_MINUTE="1", LIMITE_IP_ACTIVE="true", LIMITE_IP_PAR_MINUTE="4", FLUX_SIMULTANES_MAX="1")
    session_id = creer(banc)
    semer_generation(banc.dsn, EMAIL_ETUDIANT)
    for ip in (IP_A, IP_B):
        for _ in range(6):
            banc.client.get("/api/v1/me", headers={**banc.etudiant, **entetes_ip(ip)})
    question(banc, session_id)
    question(banc, session_id)
    comptes = [str(profil_id(banc.dsn, e)) for e in (EMAIL_ETUDIANT, EMAIL_AUTRE)]
    contenu = json.dumps(
        lire(banc.dsn, "SELECT cle, n FROM limites_debit") + [list(map(str, l)) for l in evenements_base(banc.dsn)]
    )
    assert contenu and evenements(banc.dsn)  # le test exerce bien les deux tables
    for interdit in (IP_A, IP_B, *comptes, "203.0.113", "198.51.100"):
        assert interdit not in contenu
    colonnes = lire(banc.dsn, "SELECT column_name FROM information_schema.columns WHERE table_name = 'evenements_garde_fous'")
    assert {c[0] for c in colonnes} == {"id", "type", "motif", "jour"}


# --------------------------------------------------------------------------- contrat et documentation


def test_openapi_documente_le_429_et_le_422_de_refus():
    from app.openapi_export import construire_schema

    schema = construire_schema()
    for chemin in ("/api/v1/sessions/{session_id}/messages", "/api/v1/sessions/{session_id}/messages/{message_id}/regenerate"):
        reponses = schema["paths"][chemin]["post"]["responses"]
        assert "429" in reponses and "RATE_LIMITED" in reponses["429"]["description"]
    assert "REFUS_GARDE_FOU" in schema["paths"]["/api/v1/sessions/{session_id}/messages"]["post"]["responses"]["422"]["description"]


def test_une_erreur_de_limite_est_une_erreur_applicative_avec_retry_after():
    erreur = guardrails_service.rate_limited(7)
    assert isinstance(erreur, ErreurApplicative) and (erreur.code, erreur.statut, erreur.retry_after) == ("RATE_LIMITED", 429, 7)


# --------------------------------------------------------------------------- patches de relecture (5.2)


def test_ip_illisible_en_production_400_sans_compteur_commun(construire, base_migree):
    banc = banc_ip(construire, limite=1)
    banc.app.state.settings = banc.app.state.settings.model_copy(update={"env": "production"})  # sans revalider le sel
    r = banc.client.get("/api/v1/me")  # aucun en-tête du proxy de confiance
    assert r.status_code == 400 and r.json()["code"] == "REQUETE_INVALIDE"
    assert cles(base_migree[0]) == []  # jamais mutualisée dans un compteur global
    assert banc.client.get("/api/v1/me", headers=entetes_ip(IP_A)).status_code == 401  # IP lisible : traitée normalement


def test_flux_simultanes_atomique_dix_posts_paralleles_dans_dix_sessions_au_plus_deux(fabrique, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    banc = fabrique(pipeline=PipelineFaux(delai=0.6), FLUX_SIMULTANES_MAX="2")

    async def aveugle(*_args, **_kwargs):  # le contrôle précoce ne voit rien : seul le contrôle atomique protège
        return 0

    monkeypatch.setattr(sessions_service, "compter_generations_en_cours", aveugle)
    sessions = [creer(banc) for _ in range(10)]
    barriere = Barrier(10)

    def poster(session_id):
        barriere.wait()
        return question(banc, session_id).status_code

    with ThreadPoolExecutor(10) as pool:
        statuts = list(pool.map(poster, sessions))
    assert 1 <= statuts.count(200) <= 2 and set(statuts) <= {200, 429}
    assert statuts.count(429) == 10 - statuts.count(200)
    assert evenements(banc.dsn) == ["limite_minute"]


def test_flux_simultanes_atomique_regeneration(fabrique):
    banc = fabrique(FLUX_SIMULTANES_MAX="2")
    session_id = creer(banc)
    assert question(banc, session_id).status_code == 200
    assistant = messages(banc.dsn, session_id)[1][5]
    semer_generation(banc.dsn, EMAIL_ETUDIANT)
    semer_generation(banc.dsn, EMAIL_ETUDIANT)
    proprietaire = profil_id(banc.dsn, EMAIL_ETUDIANT)

    async def appel():
        async with banc.app.state.pool.connection() as connexion:
            async with connexion.transaction():
                await sessions_service.enregistrer_regeneration(
                    connexion, proprietaire, uuid.UUID(session_id), assistant, 2, 360.0
                )

    with pytest.raises(sessions_service.FluxSimultanesAtteints):
        asyncio.run(appel())


def test_purge_opportuniste_des_compteurs_expires(base_migree, monkeypatch):
    dsn, dsn_app = base_migree
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(
            "INSERT INTO limites_debit (cle, debut, n) SELECT 'vieille' || g, now() - interval '3 hours', 1 "
            "FROM generate_series(1, 12) g"
        )
        admin.execute("INSERT INTO limites_debit (cle, debut, n) VALUES ('recente', now() - interval '30 minutes', 1)")
    monkeypatch.setattr(guardrails_service, "PURGE_UNE_REQUETE_SUR", 1)
    monkeypatch.setattr(guardrails_service, "PURGE_LOT", 5)
    executer_comptages(dsn_app, [lambda c: guardrails_service.compter(c, "ip", "x", 5, 60, SEL)])
    assert lire(dsn, "SELECT count(*) FROM limites_debit WHERE cle LIKE 'vieille%%'") == [(7,)]  # lot borné à 5
    for _ in range(2):
        executer_comptages(dsn_app, [lambda c: guardrails_service.compter(c, "ip", "x", 5, 60, SEL)])
    assert lire(dsn, "SELECT count(*) FROM limites_debit WHERE cle LIKE 'vieille%%'") == [(0,)]
    assert lire(dsn, "SELECT count(*) FROM limites_debit WHERE cle = 'recente'") == [(1,)]  # fenêtre récente conservée
    assert lire(dsn, "SELECT has_table_privilege('ragsco_app', 'limites_debit', 'DELETE')") == [(True,)]


def test_memoire_d_evenements_evince_les_plus_anciennes_et_n_oublie_jamais_de_journaliser(reel, monkeypatch):
    banc = reel()
    pool = banc.app.state.pool
    monkeypatch.setattr(guardrails_service, "PLAFOND_EVENEMENTS_VUS", 3)

    async def jouer(ip):
        await guardrails_service.journaliser_une_fois_par_fenetre(pool, "limite_ip", "ip_profil", ip, 3600, SEL)

    async def cinq():
        for i in range(5):
            await jouer(f"10.0.0.{i}")

    asyncio.run(cinq())
    assert len(evenements(banc.dsn)) == 5  # mémoire pleine : jamais « plus aucun événement »
    assert len(guardrails_service._evenements_vus) == 3  # bornée, plus anciennes évincées
    asyncio.run(jouer("10.0.0.4"))
    assert len(evenements(banc.dsn)) == 5  # une récente est toujours dédupliquée
    asyncio.run(jouer("10.0.0.0"))
    assert len(evenements(banc.dsn)) == 6  # une évincée peut être rejournalisée (unicité par processus, bornée)


def test_expiration_ordonnee_de_la_memoire(reel):
    banc = reel()
    guardrails_service._evenements_vus["x|vieux"] = 0.0  # expiré
    asyncio.run(
        guardrails_service.journaliser_une_fois_par_fenetre(banc.app.state.pool, "limite_ip", "ip_profil", "1.1.1.1", 60, SEL)
    )
    assert "x|vieux" not in guardrails_service._evenements_vus
