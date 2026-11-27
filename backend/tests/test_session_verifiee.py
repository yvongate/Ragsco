"""Story 1.6 (backend) : chaîne jeton, session Supabase, profil, statut ; adaptateur ; journal."""

import ast
import asyncio
import logging
import uuid
from pathlib import Path

import httpx
import psycopg
import pytest

from tests.fakes.session_auth_faux import FauxSessionAuth
from app.adapters.supabase_auth import SupabaseSessionAuth
from app.ports.session_auth import EtatSession
from tests.test_profil_auth import (  # noqa: F401  (fixtures réutilisées)
    IP_A,
    auth,
    base_migree,
    claims,
    cle_ec,
    cle_rsa,
    construire,
    lire,
    nb_lignes,
)
from tests.test_roles import jeton_github

ROUTES_PROTEGEES = [
    ("post", "/api/v1/me"),
    ("get", "/api/v1/me"),
    ("get", "/api/v1/admin/acces"),
]


def desactiver(dsn, email=None):
    """Désactive tous les profils, ou seulement celui de `email` s'il est fourni."""
    with psycopg.connect(dsn, autocommit=True) as c:
        if email is None:
            c.execute("UPDATE profils SET actif = false")
        else:
            c.execute("UPDATE profils SET actif = false WHERE email = %s", (email,))


def derniere_connexion(dsn):
    return lire(dsn, "SELECT derniere_connexion FROM profils")[0][0]


def appeler(client, methode, chemin, jeton):
    return getattr(client, methode)(chemin, headers=auth(jeton))


# --------------------------------------------------------------------------- chaîne nominale


def test_chaine_nominale(construire, cle_ec):
    client, app = construire()
    jeton = cle_ec.signer(claims())
    assert client.post("/api/v1/me", headers=auth(jeton)).status_code == 201
    assert client.get("/api/v1/me", headers=auth(jeton)).status_code == 200
    assert app.state.session_auth.appels == 2


# --------------------------------------------------------------------------- sans jeton


@pytest.mark.parametrize("methode,chemin", ROUTES_PROTEGEES)
def test_sans_jeton_ni_session_ni_base(construire, cle_ec, base_migree, methode, chemin):
    client, app = construire()
    for en_tetes in ({}, {"Authorization": "Bearer"}, {"Authorization": "Basic abc"}):
        r = getattr(client, methode)(chemin, headers=en_tetes)
        assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
        assert r.json()["request_id"]
    r = getattr(client, methode)(chemin, headers=auth("pas.un.jeton"))
    assert r.status_code == 401
    assert app.state.session_auth.appels == 0
    assert nb_lignes(base_migree[0], "profils") == 0
    assert nb_lignes(base_migree[0], "limites_debit") == 0


# --------------------------------------------------------------------------- e-mail absent


@pytest.mark.parametrize("methode,chemin", ROUTES_PROTEGEES)
def test_email_absent_403_sans_session_ni_ecriture(construire, cle_ec, base_migree, methode, chemin):
    client, app = construire()
    jeton = cle_ec.signer(claims(email=""))
    r = appeler(client, methode, chemin, jeton)
    assert r.status_code == 403 and r.json()["code"] == "EMAIL_ABSENT"
    assert r.json()["request_id"]
    assert app.state.session_auth.appels == 0  # décidé avant tout appel de session
    assert nb_lignes(base_migree[0], "profils") == 0
    assert nb_lignes(base_migree[0], "limites_debit") == 0


# --------------------------------------------------------------------------- session révoquée


@pytest.mark.parametrize("methode,chemin", ROUTES_PROTEGEES)
def test_session_revoquee_401_sans_lire_profils(
    construire, cle_ec, base_migree, monkeypatch, methode, chemin
):
    from app.modules.auth import repository

    client, app = construire()
    jeton = cle_ec.signer(claims())
    client.post("/api/v1/me", headers=auth(jeton))
    avant = derniere_connexion(base_migree[0])

    lectures = []
    original = repository.lire_profil

    async def espion(*args):
        lectures.append(1)
        return await original(*args)

    monkeypatch.setattr(repository, "lire_profil", espion)
    app.state.session_auth.par_jeton[jeton] = EtatSession.REVOQUEE
    r = appeler(client, methode, chemin, jeton)
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
    assert lectures == []
    assert derniere_connexion(base_migree[0]) == avant


def test_session_revoquee_avant_compte_desactive(construire, cle_ec, base_migree):
    client, app = construire()
    jeton = cle_ec.signer(claims())
    client.post("/api/v1/me", headers=auth(jeton))
    desactiver(base_migree[0])
    app.state.session_auth.etat = EtatSession.REVOQUEE
    for methode, chemin in ROUTES_PROTEGEES:
        r = appeler(client, methode, chemin, jeton)
        assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE", chemin


def test_revocation_effective_a_la_requete_suivante(construire, cle_ec):
    client, app = construire()
    jeton = cle_ec.signer(claims())
    client.post("/api/v1/me", headers=auth(jeton))
    assert client.get("/api/v1/me", headers=auth(jeton)).status_code == 200
    app.state.session_auth.etat = EtatSession.REVOQUEE  # pas de cache côté backend
    assert client.get("/api/v1/me", headers=auth(jeton)).status_code == 401


def test_post_me_session_revoquee_ni_lecture_ni_ecriture(
    construire, cle_ec, base_migree, monkeypatch
):
    from app.modules.auth import repository, service
    from app.modules.guardrails import repository as guardrails_repository

    client, app = construire(session=FauxSessionAuth(EtatSession.REVOQUEE))
    appels = []

    def espionner(module, nom):
        original = getattr(module, nom)

        async def enveloppe(*args, **kwargs):
            appels.append(nom)
            return await original(*args, **kwargs)

        monkeypatch.setattr(module, nom, enveloppe)

    espionner(service, "profil_existant")
    for nom in ("lire_profil", "toucher_connexion", "creer_profil"):
        espionner(repository, nom)
    espionner(guardrails_repository, "incrementer_compteur")  # story 5.2 : le compteur appartient à `guardrails`
    r = client.post("/api/v1/me", headers=auth(cle_ec.signer(claims())))
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
    assert appels == []
    assert nb_lignes(base_migree[0], "profils") == 0
    assert nb_lignes(base_migree[0], "limites_debit") == 0


def test_post_me_session_revoquee_avant_compte_desactive(construire, cle_ec, base_migree):
    client, app = construire()
    jeton = cle_ec.signer(claims())
    client.post("/api/v1/me", headers=auth(jeton))
    desactiver(base_migree[0])
    app.state.session_auth.etat = EtatSession.REVOQUEE
    r = client.post("/api/v1/me", headers=auth(jeton))
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"


# --------------------------------------------------------------------------- Supabase indisponible


@pytest.mark.parametrize("methode,chemin", ROUTES_PROTEGEES)
@pytest.mark.matrice("auth.indisponible")
def test_supabase_indisponible_503_echec_ferme(construire, cle_ec, base_migree, methode, chemin):
    client, app = construire(session=FauxSessionAuth(EtatSession.INDISPONIBLE))
    r = appeler(client, methode, chemin, cle_ec.signer(claims()))  # jeton localement valide
    assert r.status_code == 503
    corps = r.json()
    assert corps["code"] == "AUTH_INDISPONIBLE" and corps["request_id"]
    assert nb_lignes(base_migree[0], "profils") == 0
    assert nb_lignes(base_migree[0], "limites_debit") == 0


class SessionQuiLeve:
    async def verifier(self, jeton):
        raise RuntimeError(f"panne secrète {jeton}")


def test_exception_de_l_adaptateur_503_et_journal(construire, cle_ec, caplog):
    client, _ = construire(session=SessionQuiLeve())
    caplog.set_level(logging.DEBUG)
    jeton = cle_ec.signer(claims())
    r = client.get("/api/v1/me", headers=auth(jeton))
    assert r.status_code == 503 and r.json()["code"] == "AUTH_INDISPONIBLE"
    lignes = [x for x in caplog.records if x.getMessage() == "verification_session"]
    assert len(lignes) == 1 and lignes[0].etat == "indisponible" and lignes[0].duree_ms >= 0
    assert jeton not in " ".join(f"{x.getMessage()} {x.__dict__}" for x in caplog.records)


def test_journal_de_session_porte_l_issue(construire, cle_ec, caplog):
    client, app = construire()
    caplog.set_level(logging.DEBUG)
    jeton = cle_ec.signer(claims())
    client.post("/api/v1/me", headers=auth(jeton))
    app.state.session_auth.etat = EtatSession.REVOQUEE
    client.get("/api/v1/me", headers=auth(jeton))
    etats = [x.etat for x in caplog.records if x.getMessage() == "verification_session"]
    assert etats == ["valide", "revoquee"]


def test_annulation_non_interceptee():
    from types import SimpleNamespace

    from app.core.deps import identite_verifiee

    class Annulee:
        async def verifier(self, jeton):
            raise asyncio.CancelledError

    class Verificateur:
        async def verifier(self, jeton):
            return object()

    requete = SimpleNamespace(
        headers={"authorization": "Bearer abc"},
        app=SimpleNamespace(state=SimpleNamespace(verificateur=Verificateur(), session_auth=Annulee())),
    )
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(identite_verifiee(requete))


# --------------------------------------------------------------------------- profil absent


def test_profil_absent_401_hors_post_me(construire, cle_ec):
    client, _ = construire()
    jeton = cle_ec.signer(claims())
    for chemin in ("/api/v1/me", "/api/v1/admin/acces"):
        r = client.get(chemin, headers=auth(jeton))
        assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
    assert client.post("/api/v1/me", headers=auth(jeton)).status_code == 201


# --------------------------------------------------------------------------- compte désactivé


def test_compte_desactive_403_sans_ecriture(construire, cle_ec, base_migree):
    client, _ = construire()
    jeton = cle_ec.signer(claims())
    client.post("/api/v1/me", headers=auth(jeton))
    avant = derniere_connexion(base_migree[0])
    desactiver(base_migree[0])
    for methode, chemin in ROUTES_PROTEGEES:
        r = appeler(client, methode, chemin, jeton)
        assert r.status_code == 403, chemin
        assert r.json()["code"] == "COMPTE_DESACTIVE" and r.json()["request_id"]
    assert derniere_connexion(base_migree[0]) == avant
    assert nb_lignes(base_migree[0], "profils") == 1


def test_post_me_desactive_non_compte(construire, cle_ec, base_migree):
    client, _ = construire()
    jeton = cle_ec.signer(claims())
    client.post("/api/v1/me", headers=auth(jeton))
    compteur = lire(base_migree[0], "SELECT n FROM limites_debit")
    desactiver(base_migree[0])
    avant = derniere_connexion(base_migree[0])
    r = client.post("/api/v1/me", headers=auth(jeton))
    assert r.status_code == 403 and r.json()["code"] == "COMPTE_DESACTIVE"
    assert derniere_connexion(base_migree[0]) == avant
    assert lire(base_migree[0], "SELECT n FROM limites_debit") == compteur
    assert nb_lignes(base_migree[0], "profils") == 1


def test_post_me_desactive_entre_lecture_et_mise_a_jour(
    construire, cle_ec, base_migree, monkeypatch
):
    from app.modules.auth import service

    client, _ = construire()
    jeton = cle_ec.signer(claims())
    client.post("/api/v1/me", headers=auth(jeton))
    avant = derniere_connexion(base_migree[0])
    compteur = lire(base_migree[0], "SELECT n FROM limites_debit")

    original = service.profil_existant
    appels = []

    async def desactive_apres_la_premiere_lecture(*args):
        profil = await original(*args)
        if not appels:
            desactiver(base_migree[0])  # le compte est désactivé juste après la lecture
        appels.append(1)
        return profil

    monkeypatch.setattr(service, "profil_existant", desactive_apres_la_premiere_lecture)
    r = client.post("/api/v1/me", headers=auth(jeton))
    assert r.status_code == 403 and r.json()["code"] == "COMPTE_DESACTIVE"
    assert derniere_connexion(base_migree[0]) == avant
    assert lire(base_migree[0], "SELECT n FROM limites_debit") == compteur


def test_desactiver_filtre_par_email(construire, cle_ec, base_migree):
    client, _ = construire()
    client.post("/api/v1/me", headers=auth(cle_ec.signer(claims(email="a@example.com"))))
    client.post("/api/v1/me", headers=auth(cle_ec.signer(claims(email="b@example.com"))))
    desactiver(base_migree[0], "a@example.com")
    assert lire(base_migree[0], "SELECT email FROM profils WHERE NOT actif") == [("a@example.com",)]


def test_administrateur_desactive_403(construire, cle_ec, base_migree):
    client, _ = construire(ADMIN_EMAIL="prof@exemple.fr")
    jeton = jeton_github(cle_ec)
    assert client.post("/api/v1/me", headers=auth(jeton)).json()["role"] == "administrateur"
    assert client.get("/api/v1/admin/acces", headers=auth(jeton)).status_code == 204
    desactiver(base_migree[0])
    r = client.get("/api/v1/admin/acces", headers=auth(jeton))
    assert r.status_code == 403 and r.json()["code"] == "COMPTE_DESACTIVE"


def test_etudiant_actif_sur_route_admin_reste_acces_refuse(construire, cle_ec):
    client, _ = construire()
    jeton = cle_ec.signer(claims())
    client.post("/api/v1/me", headers=auth(jeton))
    r = client.get("/api/v1/admin/acces", headers=auth(jeton))
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE"


# --------------------------------------------------------------------------- Postgres lent


@pytest.mark.matrice("postgres.indisponible")
def test_postgres_indisponible_503(construire, cle_ec, monkeypatch):
    from psycopg import OperationalError

    from app.modules.auth import repository

    client, _ = construire()
    jeton = cle_ec.signer(claims())
    client.post("/api/v1/me", headers=auth(jeton))

    async def panne(*_):
        raise OperationalError("délai dépassé")

    monkeypatch.setattr(repository, "lire_profil", panne)
    r = client.get("/api/v1/me", headers=auth(jeton))
    assert r.status_code == 503 and r.json()["code"] == "SERVICE_INDISPONIBLE"


# --------------------------------------------------------------------------- journal


def test_duree_de_session_journalisee_sans_donnee_sensible(construire, cle_ec, caplog):
    client, _ = construire()
    caplog.set_level(logging.DEBUG)
    jeton = cle_ec.signer(claims())
    client.post("/api/v1/me", headers=auth(jeton))
    client.get("/api/v1/me", headers=auth(jeton))
    lignes = [r for r in caplog.records if r.getMessage() == "verification_session"]
    assert len(lignes) == 2
    assert all(isinstance(r.duree_ms, float) and r.duree_ms >= 0 for r in lignes)
    texte = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    for interdit in (jeton, "etudiant@example.com", IP_A, "cle-de-test"):
        assert interdit not in texte


def test_duree_de_session_dans_la_ligne_json():
    import json

    from app.core.journalisation import FormatJson

    enregistrement = logging.LogRecord("app.session", logging.INFO, "f", 1, "verification_session", (), None)
    enregistrement.duree_ms = 12.5
    assert json.loads(FormatJson().format(enregistrement))["duree_ms"] == 12.5


# --------------------------------------------------------------------------- adaptateur Supabase


def adaptateur(gestionnaire, delai=5.0):
    return SupabaseSessionAuth(
        "http://supabase.test/", "cle-service", delai, httpx.MockTransport(gestionnaire)
    )


def verifier(adapt, jeton="jeton-x"):
    return asyncio.run(adapt.verifier(jeton))


def test_adaptateur_200_valide_et_requete_attendue():
    vues = []

    def gestionnaire(requete):
        vues.append(requete)
        return httpx.Response(200, json={"id": "x"})

    assert verifier(adaptateur(gestionnaire)) is EtatSession.VALIDE
    requete = vues[0]
    assert requete.method == "GET" and str(requete.url) == "http://supabase.test/auth/v1/user"
    assert requete.headers["authorization"] == "Bearer jeton-x"
    assert requete.headers["apikey"] == "cle-service"


@pytest.mark.parametrize("statut", [401, 403])
@pytest.mark.parametrize("code", ["session_not_found", "user_not_found", "bad_jwt", "session_expired"])
def test_adaptateur_refus_avec_code_de_session_revoquee(statut, code):
    reponse = httpx.Response(statut, json={"code": statut, "error_code": code, "msg": "x"})
    assert verifier(adaptateur(lambda r: reponse)) is EtatSession.REVOQUEE


@pytest.mark.parametrize(
    "reponse",
    [
        httpx.Response(401, json={"error_code": "invalid_api_key"}),  # clé invalide
        httpx.Response(401, json={"message": "Invalid API key"}),  # sans error_code
        httpx.Response(403, json={"msg": "interdit"}),  # 403 sans code
        httpx.Response(403, json={"error_code": 403}),  # code non textuel
        httpx.Response(401, content=b"<html>pas du json</html>"),  # corps illisible
        httpx.Response(401, json=["liste"]),  # forme inattendue
        httpx.Response(401),  # corps vide
    ],
)
def test_adaptateur_refus_sans_code_de_session_indisponible(reponse, caplog):
    caplog.set_level(logging.DEBUG)
    assert verifier(adaptateur(lambda r: reponse)) is EtatSession.INDISPONIBLE
    erreurs = [x for x in caplog.records if x.levelno == logging.ERROR and x.name == "app.session"]
    assert len(erreurs) == 1
    message = erreurs[0].getMessage()
    assert str(reponse.status_code) in message and "code" in message


@pytest.mark.parametrize("statut", [500, 502, 503, 429, 404])
def test_adaptateur_autres_statuts_indisponible(statut):
    assert verifier(adaptateur(lambda r: httpx.Response(statut))) is EtatSession.INDISPONIBLE


def test_adaptateur_erreur_reseau_indisponible():
    def gestionnaire(requete):
        raise httpx.ConnectError("réseau coupé")

    assert verifier(adaptateur(gestionnaire)) is EtatSession.INDISPONIBLE


def test_adaptateur_delai_depasse_indisponible():
    class Muet(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            await asyncio.sleep(10)

    adapt = SupabaseSessionAuth("http://supabase.test", "cle", 0.1, Muet())
    assert verifier(adapt) is EtatSession.INDISPONIBLE


def test_adaptateur_journal_sans_trace_url_jeton_ni_cle(caplog):
    caplog.set_level(logging.DEBUG)

    def gestionnaire(requete):
        raise httpx.ConnectError("échec vers http://supabase.test/auth/v1/user avec jeton-secret")

    verifier(adaptateur(gestionnaire), "jeton-secret")
    assert [x.exc_info for x in caplog.records if x.name == "app.session"] == [None]
    messages = [x.getMessage() for x in caplog.records if x.name == "app.session"]
    assert messages == ["Supabase Auth injoignable : ConnectError"]
    texte = " ".join(f"{x.getMessage()} {x.__dict__}" for x in caplog.records)
    for interdit in ("jeton-secret", "cle-service", "supabase.test"):
        assert interdit not in texte


def test_adaptateur_journal_reponse_inattendue(caplog):
    caplog.set_level(logging.DEBUG)
    verifier(adaptateur(lambda r: httpx.Response(502, text="jeton-secret cle-service")), "jeton-secret")
    messages = [x.getMessage() for x in caplog.records if x.name == "app.session"]
    assert messages == ["Réponse inattendue de Supabase Auth : statut 502"]


def test_adaptateur_client_partage_et_ferme():
    appels = []

    def gestionnaire(requete):
        appels.append(1)
        return httpx.Response(200)

    adapt = adaptateur(gestionnaire)

    async def deux_appels():
        client = adapt._http
        await adapt.verifier("a")
        await adapt.verifier("b")
        assert adapt._http is client and not client.is_closed
        await adapt.fermer()
        assert client.is_closed

    asyncio.run(deux_appels())
    assert len(appels) == 2


def test_lifespan_ferme_le_client_de_l_adaptateur_reel(faire_settings):
    from fastapi.testclient import TestClient

    from app.main import creer_application

    app = creer_application(faire_settings())
    with TestClient(app):
        assert not app.state.session_auth._http.is_closed
    assert app.state.session_auth._http.is_closed


def test_application_utilise_l_adaptateur_reel_par_defaut(faire_settings):
    from app.main import creer_application

    app = creer_application(faire_settings())
    assert isinstance(app.state.session_auth, SupabaseSessionAuth)


# --------------------------------------------------------------------------- architecture


def _imports(chemin: Path) -> set[str]:
    """Tous les noms de modules et d'objets importés par un fichier (analyse `ast`)."""
    noms = set()
    for noeud in ast.walk(ast.parse(chemin.read_text(encoding="utf-8"))):
        if isinstance(noeud, ast.Import):
            noms.update(a.name for a in noeud.names)
        elif isinstance(noeud, ast.ImportFrom):
            noms.add(noeud.module or "")
            noms.update(f"{noeud.module}.{a.name}" for a in noeud.names)
    return noms


def test_routeur_sans_acces_direct_au_repository_ni_a_l_adaptateur():
    routeur = Path(__file__).resolve().parents[1] / "app" / "modules" / "auth" / "router.py"
    interdits = [
        m
        for m in _imports(routeur)
        if any(mot in m for mot in ("repository", "adapters", "session_auth", "supabase_auth"))
    ]
    assert interdits == []
    assert "app.modules.auth.service" in _imports(routeur)


def test_adapters_ne_contient_que_l_adaptateur_reel():
    dossier = Path(__file__).resolve().parents[1] / "app" / "adapters"
    assert sorted(p.name for p in dossier.glob("*.py")) == [
        "__init__.py",
        "grounding_petit_modele.py",
        "openai_embedder.py",
        "openai_llm_client.py",
        "pypdf_parser.py",
        "pypdfium_renderer.py",
        "redactor_deterministe.py",
        "reranker_petit_modele.py",
        "supabase_auth.py",
        "supabase_auth_admin.py",  # story 6.3 (liste omise avant la story 8.1)
        "supabase_storage.py",
    ]
