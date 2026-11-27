import json
import uuid
import logging

import psycopg
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from psycopg_pool import PoolTimeout
from pydantic import BaseModel

from app.core.deps import unite_de_travail
from app.core.errors import ErreurApplicative
from app.main import creer_application

ORIGINE = "http://localhost:3000"


class PoolEnPanne:
    """Pool factice dont toute connexion échoue (base en panne)."""

    def connection(self):
        raise psycopg.OperationalError("base injoignable")


class Charge(BaseModel):
    nombre: int


def construire(settings, pool=None):
    app = creer_application(settings, pool=pool)

    @app.post("/essai")
    async def essai(charge: Charge):
        return charge

    @app.get("/essai/erreur")
    async def erreur():
        raise ErreurApplicative("ACCES_REFUSE", "Accès refusé.", 403)

    @app.get("/essai/plantage")
    async def plantage():
        raise RuntimeError("secret@example.com")

    @app.get("/essai/pool")
    async def pool_sature():
        raise PoolTimeout("saturé")

    @app.get("/essai/operationnelle")
    async def operationnelle():
        raise psycopg.OperationalError("coupée")

    @app.post("/essai/ecrire/{valeur}")
    async def ecrire_valeur(valeur: str, connexion=Depends(unite_de_travail)):
        await connexion.execute("CREATE TABLE IF NOT EXISTS uow_essai (v text)")
        await connexion.execute("INSERT INTO uow_essai VALUES (%s)", (valeur,))
        if valeur == "echec":
            raise RuntimeError("annule")
        return {}

    @app.get("/essai/uow")
    async def uow(connexion=Depends(unite_de_travail)):
        ligne = await (await connexion.execute("SELECT %s AS v", (1,))).fetchone()
        return ligne

    return app


@pytest.fixture
def client_sain(faire_settings, url_admin_postgres):
    app = construire(faire_settings(DATABASE_URL=url_admin_postgres))
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client


@pytest.fixture
def client_en_panne(faire_settings):
    with TestClient(construire(faire_settings(), PoolEnPanne()), raise_server_exceptions=False) as c:
        yield c


def test_health_ok_avec_cors_exact(client_sain):
    r = client_sain.get("/health", headers={"Origin": ORIGINE})
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}
    assert r.headers["access-control-allow-origin"] == ORIGINE
    assert r.headers["x-request-id"]


def test_cors_refuse_une_autre_origine(client_sain):
    r = client_sain.get("/health", headers={"Origin": "http://autre.test"})
    assert "access-control-allow-origin" not in r.headers


def test_health_base_en_panne_503(client_en_panne):
    r = client_en_panne.get("/health", headers={"Origin": ORIGINE})
    assert r.status_code == 503
    corps = r.json()
    assert corps["code"] == "SERVICE_INDISPONIBLE"
    assert corps["request_id"] == r.headers["x-request-id"]
    assert r.headers["access-control-allow-origin"] == ORIGINE


def test_sonde_sql_mise_en_cache(faire_settings):
    appels = []

    class Connexion:
        async def execute(self, requete):
            appels.append(requete)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    class Pool:
        def connection(self):
            return Connexion()

    with TestClient(construire(faire_settings(), Pool())) as client:
        for _ in range(3):
            assert client.get("/health").status_code == 200
    # Hors lecture de la version de `vector`, journalisée au démarrage (story 2.3) : une seule sonde en cache.
    assert [a for a in appels if "pg_extension" not in a and "pg_namespace" not in a] == ["SELECT 1"]  # hors lectures de démarrage (vector, cron)


def test_validation_422_format_uniforme(client_sain):
    r = client_sain.post("/essai", json={"nombre": "mot-secret"})
    assert r.status_code == 422
    corps = r.json()
    assert corps["code"] == "REQUETE_INVALIDE"
    assert corps["request_id"] == r.headers["x-request-id"]
    assert "mot-secret" not in r.text


def test_erreur_applicative_et_404(client_sain):
    r = client_sain.get("/essai/erreur")
    assert (r.status_code, r.json()["code"]) == (403, "ACCES_REFUSE")
    r = client_sain.get("/introuvable")
    assert (r.status_code, r.json()["code"]) == (404, "NON_TROUVE")


def test_erreur_interne_sans_fuite(client_sain):
    r = client_sain.get("/essai/plantage")
    assert r.status_code == 500
    assert r.json()["code"] == "ERREUR_INTERNE"
    assert "secret@example.com" not in r.text
    assert r.headers["x-request-id"] == r.json()["request_id"]


def test_request_id_entrant_valide_repris_sinon_remplace(client_sain):
    r = client_sain.get("/health", headers={"X-Request-ID": "abcd-1234-efgh"})
    assert r.headers["x-request-id"] == "abcd-1234-efgh"
    for mauvais in ("abcd-1234-efgh\n", "court", "a" * 65, "abcd 1234 efgh"):
        r = client_sain.get("/health", headers={"X-Request-ID": mauvais})
        genere = r.headers["x-request-id"]
        assert genere != mauvais and uuid.UUID(genere)


def test_unite_de_travail(client_sain):
    assert client_sain.get("/essai/uow").json() == {"v": 1}


def test_journaux_json_sans_donnees_sensibles(client_sain):
    from app.core.journalisation import FormatJson

    lignes: list[str] = []

    class Collecteur(logging.Handler):
        def emit(self, record):  # mis en forme à l'émission, comme en production
            if record.name.startswith("app"):
                lignes.append(FormatJson().format(record))

    racine = logging.getLogger()
    collecteur = Collecteur(logging.INFO)
    ancien_niveau = racine.level
    racine.setLevel(logging.INFO)
    racine.addHandler(collecteur)
    try:
        client_sain.post(
            "/essai?email=a@b.fr",
            json={"nombre": "corps-secret"},
            headers={"Authorization": "Bearer jeton-secret"},
        )
        client_sain.get("/essai/plantage")
    finally:
        racine.removeHandler(collecteur)
        racine.setLevel(ancien_niveau)
    assert len(lignes) >= 3
    texte = " ".join(lignes)
    for interdit in ("corps-secret", "jeton-secret", "a@b.fr", "secret@example.com", "testclient"):
        assert interdit not in texte
    for ligne in lignes:
        entree = json.loads(ligne)
        if entree["logger"] not in ("app.indexation", "app.guardrails"):  # journaux de démarrage : hors requête, sans request_id
            assert entree["request_id"]


def test_docs_actifs_en_local_absents_en_production(faire_settings):
    local = TestClient(creer_application(faire_settings(ENV="local")))
    prod = TestClient(creer_application(faire_settings(ENV="production")))
    assert local.get("/docs").status_code == 200
    assert prod.get("/docs").status_code == 404
    assert prod.get("/openapi.json").status_code == 404


def test_journal_de_requete_utilise_le_modele_de_route(client_sain):
    from app.core.journalisation import FormatJson

    lignes: list[dict] = []

    class Collecteur(logging.Handler):
        def emit(self, record):
            if record.name == "app.requetes":
                lignes.append(json.loads(FormatJson().format(record)))

    racine = logging.getLogger()
    collecteur = Collecteur(logging.INFO)
    ancien = racine.level
    racine.setLevel(logging.INFO)
    racine.addHandler(collecteur)
    try:
        client_sain.post("/essai/ecrire/valeur-privee")
        client_sain.get("/chemin/inconnu/jean@x.fr")
    finally:
        racine.removeHandler(collecteur)
        racine.setLevel(ancien)
    assert [ligne["chemin"] for ligne in lignes] == ["/essai/ecrire/{valeur}", "inconnue"]


def test_unite_de_travail_commit_et_rollback(client_sain, url_admin_postgres):
    assert client_sain.post("/essai/ecrire/ok").status_code == 200
    assert client_sain.post("/essai/ecrire/echec").status_code == 500
    with psycopg.connect(url_admin_postgres) as c:
        valeurs = [ligne[0] for ligne in c.execute("SELECT v FROM uow_essai")]
        c.execute("DROP TABLE uow_essai")
    assert "ok" in valeurs and "echec" not in valeurs


def test_preflight_cors(client_sain):
    demande = {"Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "Authorization"}
    ok = client_sain.options("/health", headers={"Origin": ORIGINE, **demande})
    assert ok.status_code == 200
    assert ok.headers["access-control-allow-origin"] == ORIGINE
    refuse = client_sain.options("/health", headers={"Origin": "http://autre.test", **demande})
    assert refuse.status_code == 400
    assert "access-control-allow-origin" not in refuse.headers


@pytest.mark.parametrize("chemin", ["/essai/pool", "/essai/operationnelle"])
def test_erreurs_base_donnees_donnent_503(client_sain, chemin):
    r = client_sain.get(chemin)
    assert r.status_code == 503
    assert r.json()["code"] == "SERVICE_INDISPONIBLE"
    assert r.json()["request_id"] == r.headers["x-request-id"]
    assert r.headers["retry-after"] == "5"


def test_create_app_journaux_json_sans_acces_uvicorn(monkeypatch, variables_valides, url_admin_postgres, capsys):
    from app.main import create_app

    for k, v in {**variables_valides, "DATABASE_URL": url_admin_postgres}.items():
        monkeypatch.setenv(k, v)
    racine = logging.getLogger()
    handlers, niveau = racine.handlers[:], racine.level
    try:
        app = create_app()
        with TestClient(app) as client:
            client.get("/health")
        logging.getLogger("uvicorn.access").info("127.0.0.1 - GET /health")
        sortie = capsys.readouterr().out
        lignes = [json.loads(ligne) for ligne in sortie.splitlines() if ligne.strip()]
        assert any(ligne["logger"] == "app.requetes" and ligne["request_id"] for ligne in lignes)
        assert all(ligne["logger"] != "uvicorn.access" for ligne in lignes)
        assert "127.0.0.1" not in sortie
    finally:
        racine.handlers[:], racine.level = handlers, niveau
        logging.getLogger("uvicorn.access").disabled = False
