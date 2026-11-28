"""Story 1.4 (backend) : migration 0001, vérification du jeton, POST /api/v1/me, limite par IP.

Aucun accès réseau : les jetons sont signés avec des clés locales et le JWKS est simulé.
Les requêtes de l'application passent par le rôle applicatif `ragsco_app` (droits minimaux, RLS).
"""

import asyncio
import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import jwt
import psycopg
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from tests.fakes.session_auth_faux import FauxSessionAuth
from app.core.config import Settings
from app.core.guardrails import LimiteDebit, charger_limite
from app.core import jeton as module_jeton
from app.core.errors import ErreurApplicative
from app.core.jeton import VerificateurJeton
from app.main import creer_application
from app.migrate import DOSSIER_PAR_DEFAUT, appliquer_migrations
from app.modules.auth import repository
from app.modules.auth.service import cle_limite, extraire_ip

SUPABASE_URL = "http://localhost:54321"
EMETTEUR = f"{SUPABASE_URL}/auth/v1"
SEL = "sel-de-test"
MOT_DE_PASSE_ROLE = "mot-de-passe-de-test"
IP_A = "203.0.113.7"


# --------------------------------------------------------------------------- jetons


class Cle:
    """Paire de clés locale et son entrée JWKS."""

    def __init__(self, kid: str, alg: str = "ES256") -> None:
        self.kid, self.alg = kid, alg
        if alg == "RS256":
            self.privee = rsa.generate_private_key(65537, 2048)
            algo = jwt.algorithms.RSAAlgorithm
        else:
            self.privee = ec.generate_private_key(ec.SECP256R1())
            algo = jwt.algorithms.ECAlgorithm
        self.jwk = {**algo.to_jwk(self.privee.public_key(), as_dict=True)}
        self.jwk.update(kid=kid, alg=alg, use="sig")

    def signer(self, claims: dict, **entetes) -> str:
        return jwt.encode(
            claims, self.privee, algorithm=self.alg, headers={"kid": self.kid, **entetes}
        )


def claims(sub=None, **surcharges) -> dict:
    base = {
        "sub": str(sub or uuid.uuid4()),
        "email": "etudiant@example.com",
        "iss": EMETTEUR,
        "aud": "authenticated",
        "exp": int(time.time()) + 3600,
        "user_metadata": {"full_name": "Étudiante Test"},
    }
    base.update(surcharges)
    return {k: v for k, v in base.items() if v is not None}


@pytest.fixture(scope="module")
def cle_ec() -> Cle:
    return Cle("cle-ec")


@pytest.fixture(scope="module")
def cle_rsa() -> Cle:
    return Cle("cle-rsa", "RS256")


def auth(jeton: str, ip: str | None = IP_A) -> dict:
    en_tetes = {"Authorization": f"Bearer {jeton}"}
    if ip:
        en_tetes["X-Forwarded-For"] = ip
    return en_tetes


# --------------------------------------------------------------------------- base et application


@pytest.fixture
def base_migree(base_vierge):
    """Base neuve avec 0001 appliquée ; renvoie (dsn propriétaire, dsn du rôle applicatif)."""
    appliquer_migrations(base_vierge)
    with psycopg.connect(base_vierge, autocommit=True) as admin:
        admin.execute(f"ALTER ROLE ragsco_app PASSWORD '{MOT_DE_PASSE_ROLE}'")
    dsn_app = make_conninfo(base_vierge, user="ragsco_app", password=MOT_DE_PASSE_ROLE)
    return base_vierge, dsn_app


@pytest.fixture
def construire(base_migree, cle_ec, cle_rsa, faire_settings):
    """Fabrique (client, application) ; `jwks` est la liste des clés servies par le JWKS simulé."""
    clients: list[TestClient] = []

    def _construire(jwks=None, session=None, app_kwargs=None, **surcharges):
        cles = [cle_ec.jwk, cle_rsa.jwk] if jwks is None else jwks

        async def recuperer():
            if isinstance(cles, Exception):
                raise cles
            return {"keys": cles}

        reglages: Settings = faire_settings(
            DATABASE_URL=base_migree[1], SUPABASE_URL=SUPABASE_URL, IP_SEL=SEL, **surcharges
        )
        app = creer_application(
            reglages,
            verificateur=VerificateurJeton(SUPABASE_URL, recuperer=recuperer),
            session_auth=session or FauxSessionAuth(),
            **(app_kwargs or {}),
        )
        client = TestClient(app, raise_server_exceptions=False)
        client.__enter__()
        clients.append(client)
        return client, app

    yield _construire
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def client(construire):
    return construire()[0]


def lire(dsn: str, requete: str, params=()):
    with psycopg.connect(dsn) as c:
        return c.execute(requete, params).fetchall()


def nb_lignes(dsn: str, table: str) -> int:
    return lire(dsn, f"SELECT count(*) FROM {table}")[0][0]


# --------------------------------------------------------------------------- migration


def test_migration_0001_applique_une_fois_avec_rls(base_vierge):
    assert appliquer_migrations(base_vierge) == [
        "0001_profils.sql",
        "0002_role_profils.sql",
        "0003_mode_affichage.sql",
        "0004_information_vue.sql",
        "0005_documents.sql",
        "0006_passages.sql",
        "0007_progression_indexation.sql",
        "0008_vision.sql",
        "0009_decision_passages.sql",
        "0010_suppression_documents.sql",
        "0011_sessions_messages.sql",
        "0012_decision_reponse.sql",
        "0013_sources_citees.sql",
        "0014_complement_web.sql",
        "0015_actions_reponse.sql",
        "0016_citations_document_supprime.sql",
        "0017_index_liste_sessions.sql",
        "0018_resume_session.sql",
        "0019_recherche_sessions.sql",
        "0020_suppression_sessions.sql",
        "0021_evenements_garde_fous.sql",
        "0022_motif_retrait.sql",
        "0023_sujet_sensible.sql",
        "0024_purge_garde_fous.sql",
        "0025_compteurs.sql",
        "0026_suppression_compte.sql",
        "0027_metadonnees_documents.sql",
        "0028_enonce_exercice.sql",
        "0029_demande_quiz.sql",
    ]
    assert appliquer_migrations(base_vierge) == []
    tables = {
        ligne[0]
        for ligne in lire(
            base_vierge,
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'",
        )
    }
    assert tables == {
        "profils",
        "compteurs_agreges",  # story 6.1
        "compteurs_profil",
        "limites_debit",
        "schema_migrations",
        "matieres",
        "documents",
        "indexation",
        "passages",
        "sessions",
        "messages",
        "sources_citees",
        "evenements_garde_fous",
    }
    rls = dict(
        lire(
            base_vierge,
            "SELECT relname, relrowsecurity FROM pg_class WHERE relname IN ('profils', 'limites_debit')",
        )
    )
    assert rls == {"profils": True, "limites_debit": True}


def test_role_applicatif_droits_minimaux(base_migree):
    admin, dsn_app = base_migree
    with psycopg.connect(dsn_app, autocommit=True) as c:
        c.execute("INSERT INTO profils (id, email) VALUES (%s, 'a@example.com')", (uuid.uuid4(),))
        assert c.execute("SELECT count(*) FROM profils").fetchone()[0] == 1  # la RLS laisse passer ce rôle
        for requete in (
            "TRUNCATE profils",  # `DELETE FROM profils` est accordé depuis la migration 0026 (suppression de compte, story 8.1)
            "CREATE TABLE intruse (x int)",
            "ALTER TABLE profils ADD COLUMN y int",
            "DROP TABLE profils",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(requete)


def test_rls_refuse_anon_et_authenticated(base_vierge):
    with psycopg.connect(base_vierge, autocommit=True) as admin:
        for role in ("anon", "authenticated"):
            admin.execute(
                f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') "
                f"THEN CREATE ROLE {role} NOLOGIN; END IF; END $$"
            )
    appliquer_migrations(base_vierge)
    with psycopg.connect(base_vierge, autocommit=True) as admin:
        admin.execute("INSERT INTO profils (id, email) VALUES (%s, 'a@example.com')", (uuid.uuid4(),))
        for role in ("anon", "authenticated"):
            admin.execute(f"SET ROLE {role}")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):  # droits retirés
                admin.execute("SELECT * FROM profils")
            admin.execute("RESET ROLE")
            # Même avec un droit rendu, la RLS sans politique ne laisse voir aucune ligne.
            admin.execute(f"GRANT SELECT ON profils TO {role}")
            admin.execute(f"SET ROLE {role}")
            assert admin.execute("SELECT count(*) FROM profils").fetchone()[0] == 0
            admin.execute("RESET ROLE")
            admin.execute(f"REVOKE SELECT ON profils FROM {role}")


# --------------------------------------------------------------------------- création et reconnexion


def test_creation_201_puis_200_sans_ecraser(client, cle_ec, base_migree):
    identifiant = uuid.uuid4()
    r1 = client.post("/api/v1/me", headers=auth(cle_ec.signer(claims(identifiant))))
    assert r1.status_code == 201
    assert r1.json() == {
        "id": str(identifiant),
        "email": "etudiant@example.com",
        "nom": "Étudiante Test",
        "actif": True,
        "role": "etudiant",
        "mode_affichage": "systeme",
        "information_vue": False,
        "longueur_max_question": 2000,
    }
    premiere = lire(base_migree[0], "SELECT derniere_connexion FROM profils")[0][0]
    assert premiere is not None and premiere.utcoffset().total_seconds() == 0

    autre = claims(identifiant, email="autre@example.com", user_metadata={"full_name": "Autre"})
    r2 = client.post("/api/v1/me", headers=auth(cle_ec.signer(autre)))
    assert r2.status_code == 200
    assert r2.json() == r1.json()
    assert nb_lignes(base_migree[0], "profils") == 1
    assert lire(base_migree[0], "SELECT derniere_connexion FROM profils")[0][0] > premiere


def test_nom_absent_donne_null(client, cle_ec):
    reponse = client.post("/api/v1/me", headers=auth(cle_ec.signer(claims(user_metadata=None))))
    assert reponse.status_code == 201 and reponse.json()["nom"] is None


def test_compte_desactive_refuse_sur_post_me(client, cle_ec, base_migree):
    # Depuis la story 1.6 : 403 COMPTE_DESACTIVE (détail dans test_session_verifiee.py).
    identifiant = uuid.uuid4()
    client.post("/api/v1/me", headers=auth(cle_ec.signer(claims(identifiant))))
    with psycopg.connect(base_migree[0], autocommit=True) as admin:
        admin.execute("UPDATE profils SET actif = false")
    reponse = client.post("/api/v1/me", headers=auth(cle_ec.signer(claims(identifiant))))
    assert reponse.status_code == 403 and reponse.json()["code"] == "COMPTE_DESACTIVE"


def test_jeton_rs256_accepte(client, cle_rsa):
    reponse = client.post("/api/v1/me", headers=auth(cle_rsa.signer(claims())))
    assert reponse.status_code == 201


# --------------------------------------------------------------------------- jetons invalides


def _jeton_alg_none(c) -> str:
    return jwt.encode(claims(), None, algorithm="none", headers={"kid": c.kid})


def _jeton_symetrique(c) -> str:
    return jwt.encode(claims(), "x" * 64, algorithm="HS256", headers={"kid": c.kid})


CAS_INVALIDES = {
    "signature": lambda c: Cle(c.kid).signer(claims()),  # même kid, autre clé
    "iss": lambda c: c.signer(claims(iss="https://autre.example.com/auth/v1")),
    "aud": lambda c: c.signer(claims(aud="anon")),
    "exp_passe": lambda c: c.signer(claims(exp=int(time.time()) - 10)),
    "exp_absent": lambda c: c.signer(claims(exp=None)),
    "sub_absent": lambda c: c.signer(claims(sub=None) | {"sub": None}),
    "sub_pas_uuid": lambda c: c.signer(claims(sub="pas-un-uuid")),
    "alg_none": _jeton_alg_none,
    "alg_symetrique": _jeton_symetrique,
    "kid_inconnu": lambda c: Cle("autre-kid").signer(claims()),
    "n_importe_quoi": lambda c: "pas.un.jeton",
}


@pytest.mark.parametrize("cas", CAS_INVALIDES)
def test_jeton_invalide_401_sans_ecriture(client, cle_ec, base_migree, cas):
    jeton = CAS_INVALIDES[cas](cle_ec)
    reponse = client.post("/api/v1/me", headers=auth(jeton))
    assert reponse.status_code == 401
    corps = reponse.json()
    assert corps["code"] == "CONNEXION_EXPIREE" and corps["request_id"]
    assert nb_lignes(base_migree[0], "profils") == 0
    assert nb_lignes(base_migree[0], "limites_debit") == 0


# Compte GitHub à e-mail masqué ou absent : jeton valide, mais sans e-mail principal utilisable.
CAS_EMAIL_ABSENT = {
    "email_null": lambda c: c.signer(claims(email=None)),
    "email_cle_absente": lambda c: c.signer({k: v for k, v in claims().items() if k != "email"}),
    "email_vide": lambda c: c.signer(claims(email="")),
    "email_blanc": lambda c: c.signer(claims(email="   ")),
    "email_nul": lambda c: c.signer(claims(email="a\x00@example.com")),
    "email_pas_texte": lambda c: c.signer(claims(email=42)),
}


@pytest.mark.parametrize("cas", CAS_EMAIL_ABSENT)
def test_email_absent_403_sans_ecriture(client, cle_ec, base_migree, cas):
    jeton = CAS_EMAIL_ABSENT[cas](cle_ec)
    reponse = client.post("/api/v1/me", headers=auth(jeton))
    assert reponse.status_code == 403
    corps = reponse.json()
    assert corps["code"] == "EMAIL_ABSENT" and corps["request_id"]
    assert nb_lignes(base_migree[0], "profils") == 0
    assert nb_lignes(base_migree[0], "limites_debit") == 0


@pytest.mark.parametrize(
    "en_tetes", [{}, {"Authorization": "Bearer"}, {"Authorization": "Basic abc"}, {"Authorization": ""}]
)
def test_en_tete_absent_ou_mal_forme_401(client, en_tetes):
    reponse = client.post("/api/v1/me", headers=en_tetes)
    assert reponse.status_code == 401 and reponse.json()["code"] == "CONNEXION_EXPIREE"


def test_jwks_indisponible_503_sans_acces(construire, cle_ec, base_migree):
    client, _ = construire(jwks=OSError("réseau coupé"))
    reponse = client.post("/api/v1/me", headers=auth(cle_ec.signer(claims())))
    assert reponse.status_code == 503
    assert reponse.json()["code"] == "AUTH_INDISPONIBLE" and reponse.json()["request_id"]
    assert nb_lignes(base_migree[0], "profils") == 0


def test_jwks_mis_en_cache(construire, cle_ec):
    appels = []

    async def recuperer():
        appels.append(1)
        return {"keys": [cle_ec.jwk]}

    client, app = construire()
    app.state.verificateur = VerificateurJeton(SUPABASE_URL, recuperer=recuperer)
    for _ in range(3):
        assert client.post("/api/v1/me", headers=auth(cle_ec.signer(claims()))).status_code == 201
    assert len(appels) == 1


def test_url_jwks_derivee_de_supabase_url():
    v = VerificateurJeton("https://projet.supabase.co/")
    assert v.url_jwks == "https://projet.supabase.co/auth/v1/.well-known/jwks.json"
    assert v.emetteur == "https://projet.supabase.co/auth/v1"


# --------------------------------------------------------------------------- concurrence


def test_appels_simultanes_une_seule_ligne(client, cle_ec, base_migree):
    identifiant = uuid.uuid4()

    def appel(_):
        return client.post("/api/v1/me", headers=auth(cle_ec.signer(claims(identifiant)))).status_code

    with ThreadPoolExecutor(8) as pool:
        statuts = list(pool.map(appel, range(8)))
    assert sorted(set(statuts)) in ([200, 201], [201])
    assert statuts.count(201) == 1
    assert nb_lignes(base_migree[0], "profils") == 1
    # Les appels qui n'ont pas créé n'ont pas été comptés.
    assert lire(base_migree[0], "SELECT n FROM limites_debit")[0][0] == 1


# --------------------------------------------------------------------------- limite par IP


def test_limite_initiale_dans_guardrails():
    limite = charger_limite("creation_profil_par_ip")
    assert (limite.max, limite.fenetre_secondes) == (30, 3600)


def test_limite_atteinte_429_sans_profil_et_ip_hachee(construire, cle_ec, base_migree):
    client, app = construire()
    app.state.limite_creation_profil = LimiteDebit(3, 3600)
    for _ in range(3):
        assert client.post("/api/v1/me", headers=auth(cle_ec.signer(claims()))).status_code == 201

    reponse = client.post("/api/v1/me", headers=auth(cle_ec.signer(claims())))
    assert reponse.status_code == 429
    corps = reponse.json()
    assert corps["code"] == "RATE_LIMITED" and corps["request_id"]
    assert 1 <= corps["retry_after"] <= 3600
    assert reponse.headers["retry-after"] == str(corps["retry_after"])
    assert nb_lignes(base_migree[0], "profils") == 3
    cles = lire(base_migree[0], "SELECT cle, n FROM limites_debit")
    assert cles == [(cle_limite(IP_A, SEL), 3)]
    assert IP_A not in cles[0][0]


def test_profil_existant_a_la_limite_repond_200_sans_compter(construire, cle_ec, base_migree):
    client, app = construire()
    app.state.limite_creation_profil = LimiteDebit(1, 3600)
    existant = uuid.uuid4()
    assert client.post("/api/v1/me", headers=auth(cle_ec.signer(claims(existant)))).status_code == 201
    assert client.post("/api/v1/me", headers=auth(cle_ec.signer(claims()))).status_code == 429
    for _ in range(3):
        assert client.post("/api/v1/me", headers=auth(cle_ec.signer(claims(existant)))).status_code == 200
    assert lire(base_migree[0], "SELECT n FROM limites_debit")[0][0] == 1


def test_creations_en_parallele_ne_depassent_jamais_la_limite(construire, cle_ec, base_migree):
    client, app = construire()
    app.state.limite_creation_profil = LimiteDebit(5, 3600)

    def appel(_):
        return client.post("/api/v1/me", headers=auth(cle_ec.signer(claims()))).status_code

    with ThreadPoolExecutor(12) as pool:
        statuts = list(pool.map(appel, range(12)))
    assert statuts.count(201) == 5 and statuts.count(429) == 7
    assert nb_lignes(base_migree[0], "profils") == 5
    assert lire(base_migree[0], "SELECT n FROM limites_debit")[0][0] == 5


def test_fenetre_expiree_remet_le_compteur_a_zero(construire, cle_ec, base_migree):
    client, app = construire()
    app.state.limite_creation_profil = LimiteDebit(1, 3600)
    assert client.post("/api/v1/me", headers=auth(cle_ec.signer(claims()))).status_code == 201
    assert client.post("/api/v1/me", headers=auth(cle_ec.signer(claims()))).status_code == 429
    with psycopg.connect(base_migree[0], autocommit=True) as admin:
        admin.execute("UPDATE limites_debit SET debut = now() - interval '2 hours'")
    assert client.post("/api/v1/me", headers=auth(cle_ec.signer(claims()))).status_code == 201
    assert lire(base_migree[0], "SELECT n FROM limites_debit")[0][0] == 1


def test_ips_differentes_comptees_separement(construire, cle_ec):
    client, app = construire()
    app.state.limite_creation_profil = LimiteDebit(1, 3600)
    for ip, attendu in (("203.0.113.1", 201), ("203.0.113.2", 201), ("203.0.113.1", 429)):
        reponse = client.post("/api/v1/me", headers=auth(cle_ec.signer(claims()), ip))
        assert reponse.status_code == attendu


def test_sans_ip_exploitable_creations_limitees_ensemble(construire, cle_ec, base_migree):
    client, app = construire()
    app.state.limite_creation_profil = LimiteDebit(2, 3600)
    statuts = [
        client.post("/api/v1/me", headers=auth(cle_ec.signer(claims()), ip)).status_code
        for ip in (None, "pas-une-ip", None)
    ]
    assert statuts == [201, 201, 429]
    assert [c[0] for c in lire(base_migree[0], "SELECT cle FROM limites_debit")] == [
        cle_limite(None, SEL)
    ]


def test_rang_du_proxy_de_confiance(construire, cle_ec, base_migree):
    client, _ = construire(PROXY_RANG_IP=2)
    client.post(
        "/api/v1/me",
        headers=auth(cle_ec.signer(claims()), "9.9.9.9, 198.51.100.4, 10.0.0.1"),
    )
    assert [c[0] for c in lire(base_migree[0], "SELECT cle FROM limites_debit")] == [
        cle_limite("198.51.100.4", SEL)
    ]


def test_extraire_ip():
    assert extraire_ip("1.1.1.1, 2.2.2.2", 1) == "2.2.2.2"  # la valeur du client (à gauche) est ignorée
    assert extraire_ip("1.1.1.1, 2.2.2.2", 2) == "1.1.1.1"
    assert extraire_ip("1.1.1.1", 2) is None
    assert extraire_ip("1.1.1.1", 0) is None
    assert extraire_ip(None, 1) is None
    assert extraire_ip("n'importe quoi", 1) is None
    assert extraire_ip("2001:db8::1", 1) == "2001:db8::/64"


def test_sel_different_donne_cle_differente():
    assert cle_limite(IP_A, "a") != cle_limite(IP_A, "b")
    assert IP_A not in cle_limite(IP_A, "a")


# --------------------------------------------------------------------------- configuration et journaux


def test_ip_sel_requis_en_production(faire_settings):
    with pytest.raises(ValueError, match="IP_SEL"):
        faire_settings(ENV="production", IP_SEL=None)
    with pytest.raises(ValueError, match="IP_SEL"):
        faire_settings(ENV="production", IP_SEL="trop court")
    with pytest.raises(ValueError, match="IP_SEL"):
        faire_settings(ENV="production", IP_SEL="a b c d e f g h i j k l m n o")  # 15 non blancs
    sel = "un-sel-assez-long-1234"
    assert faire_settings(ENV="production", IP_SEL=sel).sel_ip == sel


def test_aucune_donnee_sensible_dans_les_journaux(client, cle_ec, caplog):
    caplog.set_level(logging.DEBUG)
    jeton = cle_ec.signer(claims())
    mauvais = Cle(cle_ec.kid).signer(claims(email="secret@example.com"))
    client.post("/api/v1/me", headers=auth(jeton))
    client.post("/api/v1/me", headers=auth(mauvais))
    texte = " ".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    for interdit in (jeton, mauvais, "etudiant@example.com", "secret@example.com", IP_A):
        assert interdit not in texte


# --------------------------------------------------------------------------- IP : en-têtes multiples, ports, IPv6


def test_extraire_ip_port_et_ipv6():
    assert extraire_ip("1.1.1.1, 2.2.2.2:5678", 1) == "2.2.2.2"
    assert extraire_ip("[2001:db8:1:2::9]:443", 1) == "2001:db8:1:2::/64"
    assert extraire_ip("[2001:db8:1:2::9]", 1) == "2001:db8:1:2::/64"
    assert extraire_ip("2001:db8:1:2:aaaa::1", 1) == "2001:db8:1:2::/64"
    assert extraire_ip("::ffff:1.2.3.4", 1) == "1.2.3.4"
    assert extraire_ip("1.2.3.4:abc", 1) is None


def test_plusieurs_lignes_xff_lues_ensemble(construire, cle_ec, base_migree):
    client, _ = construire()
    # Le client fournit une première ligne ; le proxy ajoute la sienne : rang 1 = la dernière.
    en_tetes = [("Authorization", f"Bearer {cle_ec.signer(claims())}")]
    en_tetes += [("X-Forwarded-For", "9.9.9.9"), ("X-Forwarded-For", "198.51.100.4")]
    client.post("/api/v1/me", headers=en_tetes)
    assert [c[0] for c in lire(base_migree[0], "SELECT cle FROM limites_debit")] == [
        cle_limite("198.51.100.4", SEL)
    ]


def test_ipv6_meme_64_comptees_ensemble(construire, cle_ec):
    client, app = construire()
    app.state.limite_creation_profil = LimiteDebit(1, 3600)
    for ip, attendu in (
        ("2001:db8:1:2::1", 201),
        ("2001:db8:1:2:ffff::7", 429),
        ("2001:db8:1:3::1", 201),
    ):
        reponse = client.post("/api/v1/me", headers=auth(cle_ec.signer(claims()), ip))
        assert reponse.status_code == attendu


def test_proxy_rang_zero_ignore_l_en_tete(construire, cle_ec, base_migree):
    client, _ = construire(PROXY_RANG_IP=0)
    client.post("/api/v1/me", headers=auth(cle_ec.signer(claims()), "198.51.100.4"))
    assert [c[0] for c in lire(base_migree[0], "SELECT cle FROM limites_debit")] == [
        cle_limite(None, SEL)
    ]


def test_conflit_sans_profil_visible_donne_503(construire, cle_ec, base_migree, monkeypatch):
    async def conflit(*_):
        return None

    monkeypatch.setattr(repository, "creer_profil", conflit)
    client, _ = construire()
    reponse = client.post("/api/v1/me", headers=auth(cle_ec.signer(claims())))
    assert reponse.status_code == 503 and reponse.json()["code"] == "AUTH_INDISPONIBLE"
    assert nb_lignes(base_migree[0], "profils") == 0


# --------------------------------------------------------------------------- champs du jeton


def test_nul_dans_le_nom_retire_et_dans_l_email_refuse(client, cle_ec, base_migree):
    ok = client.post(
        "/api/v1/me",
        headers=auth(cle_ec.signer(claims(user_metadata={"full_name": "Ada\x00 Lovelace"}))),
    )
    assert ok.status_code == 201 and ok.json()["nom"] == "Ada Lovelace"
    refuse = client.post(
        "/api/v1/me", headers=auth(cle_ec.signer(claims(email="a\x00b@example.com")))
    )
    assert refuse.status_code == 403 and refuse.json()["code"] == "EMAIL_ABSENT"
    assert nb_lignes(base_migree[0], "profils") == 1


@pytest.mark.parametrize(
    ("metadonnees", "attendu"),
    [
        ({"full_name": "Ada Lovelace", "name": "Autre", "user_name": "ada"}, "Ada Lovelace"),
        ({"name": "Ada L.", "user_name": "ada"}, "Ada L."),
        ({"full_name": "  ", "name": "", "user_name": "ada"}, "ada"),
        ({"user_name": "ada", "avatar_url": "https://example.com/a.png"}, "ada"),
        ({"full_name": 12, "name": None, "user_name": "ada"}, "ada"),
        ({"avatar_url": "https://example.com/a.png"}, None),
    ],
)
def test_nom_github_ordre_full_name_name_user_name(client, cle_ec, metadonnees, attendu):
    reponse = client.post(
        "/api/v1/me", headers=auth(cle_ec.signer(claims(user_metadata=metadonnees)))
    )
    assert reponse.status_code == 201 and reponse.json()["nom"] == attendu


def test_troncatures_email_et_nom(client, cle_ec):
    email = "e" * 400 + "@example.com"
    reponse = client.post(
        "/api/v1/me",
        headers=auth(cle_ec.signer(claims(email=email, user_metadata={"name": "n" * 300}))),
    )
    corps = reponse.json()
    assert reponse.status_code == 201
    assert corps["email"] == email[:320] and len(corps["nom"]) == 200


# --------------------------------------------------------------------------- marge d'horloge


@pytest.mark.parametrize("decalage, statut", [(5, 201), (60, 401)])
def test_marge_d_horloge(client, cle_ec, decalage, statut):
    maintenant = int(time.time())
    jeton = cle_ec.signer(claims(iat=maintenant + decalage, nbf=maintenant + decalage))
    assert client.post("/api/v1/me", headers=auth(jeton)).status_code == statut


def test_exp_depasse_de_peu_accepte(client, cle_ec):
    jeton = cle_ec.signer(claims(exp=int(time.time()) - 5))
    assert client.post("/api/v1/me", headers=auth(jeton)).status_code == 201


# --------------------------------------------------------------------------- politique de cache du JWKS


def executer(coro):
    return asyncio.run(coro)


def verificateur(jeux, appels=None):
    """Vérificateur dont le JWKS suit `jeux` (un élément par récupération ; Exception = échec)."""
    restant = list(jeux)

    async def recuperer():
        if appels is not None:
            appels.append(1)
        element = restant.pop(0) if len(restant) > 1 else restant[0]
        if isinstance(element, Exception):
            raise element
        return {"keys": element}

    return VerificateurJeton(SUPABASE_URL, ttl_secondes=600, recuperer=recuperer)


def code_erreur(v, jeton):
    with pytest.raises(ErreurApplicative) as exc:
        executer(v.verifier(jeton))
    return exc.value.code


def test_ttl_echu_recharge(cle_ec):
    appels = []
    v = verificateur([[cle_ec.jwk]], appels)
    jeton = cle_ec.signer(claims())
    executer(v.verifier(jeton))
    executer(v.verifier(jeton))
    assert len(appels) == 1
    v._expire_a = time.monotonic() - 1
    executer(v.verifier(jeton))
    assert len(appels) == 2


def test_kid_inconnu_au_plus_un_rechargement_par_intervalle(cle_ec):
    appels = []
    v = verificateur([[cle_ec.jwk]], appels)
    inconnu = Cle("inconnue").signer(claims())
    executer(v.verifier(cle_ec.signer(claims())))
    assert code_erreur(v, inconnu) == "CONNEXION_EXPIREE"  # récupération récente : pas de rechargement
    assert code_erreur(v, inconnu) == "CONNEXION_EXPIREE"
    assert len(appels) == 1
    v._derniere_recuperation -= module_jeton.INTERVALLE_RECHARGE_MIN_SECONDES
    assert code_erreur(v, inconnu) == "CONNEXION_EXPIREE"
    assert code_erreur(v, inconnu) == "CONNEXION_EXPIREE"
    assert len(appels) == 2


def test_cle_ajoutee_acceptee_apres_l_intervalle(cle_ec, cle_rsa):
    v = verificateur([[cle_ec.jwk], [cle_ec.jwk, cle_rsa.jwk]])
    executer(v.verifier(cle_ec.signer(claims())))
    jeton = cle_rsa.signer(claims())
    assert code_erreur(v, jeton) == "CONNEXION_EXPIREE"
    v._derniere_recuperation -= module_jeton.INTERVALLE_RECHARGE_MIN_SECONDES
    assert executer(v.verifier(jeton)).email == "etudiant@example.com"


def test_echec_de_recuperation_puis_echec_rapide(cle_ec):
    appels = []
    v = verificateur([OSError("coupé"), [cle_ec.jwk]], appels)
    jeton = cle_ec.signer(claims())
    assert code_erreur(v, jeton) == "AUTH_INDISPONIBLE"
    assert code_erreur(v, jeton) == "AUTH_INDISPONIBLE"  # sans nouvelle tentative
    assert len(appels) == 1
    v._derniere_recuperation -= module_jeton.INTERVALLE_RECHARGE_MIN_SECONDES
    assert executer(v.verifier(jeton)).email  # la récupération suivante réussit


def test_cle_sans_alg_acceptee_selon_son_type(cle_ec, cle_rsa):
    sans_alg = [{k: v for k, v in c.jwk.items() if k != "alg"} for c in (cle_ec, cle_rsa)]
    v = verificateur([sans_alg])
    assert executer(v.verifier(cle_ec.signer(claims()))).id
    assert executer(v.verifier(cle_rsa.signer(claims()))).id


def test_cle_mal_formee_ignoree(cle_ec):
    cassee = {"kty": "EC", "crv": "P-256", "kid": "cassee", "alg": "ES256", "x": "!", "y": "!"}
    v = verificateur([[cassee, {"kid": "sans-type"}, cle_ec.jwk]])
    assert executer(v.verifier(cle_ec.signer(claims()))).id


@pytest.mark.parametrize("jeu", [[], [{"kid": "x", "kty": "oct", "alg": "HS256", "k": "YQ"}]])
def test_jeu_vide_ou_sans_cle_utilisable_503(cle_ec, jeu):
    assert code_erreur(verificateur([jeu]), cle_ec.signer(claims())) == "AUTH_INDISPONIBLE"


def test_eddsa_refuse():
    assert "EdDSA" not in module_jeton.ALGORITHMES_AUTORISES


# --------------------------------------------------------------------------- guardrails.yaml (chemins d'erreur)


@pytest.mark.parametrize(
    "contenu",
    [
        "limites: {}\n",
        "limites:\n  l: {max: 3}\n",
        "limites:\n  l: {max: 0, fenetre_secondes: 10}\n",
        "limites:\n  l: {max: 3, fenetre_secondes: 0}\n",
        "limites:\n  l: {max: trois, fenetre_secondes: 10}\n",
        "limites:\n  l: {max: 3.5, fenetre_secondes: 10}\n",
        "limites:\n  l: {max: 3, fenetre_secondes: null}\n",
        "limites: 5\n",
        "- liste\n",
    ],
)
def test_guardrails_invalide_leve_valueerror(tmp_path, contenu):
    fichier = tmp_path / "g.yaml"
    fichier.write_text(contenu, encoding="utf-8")
    with pytest.raises(ValueError, match="guardrails.yaml"):
        charger_limite("l", fichier)


def test_guardrails_fichier_absent(tmp_path):
    with pytest.raises(ValueError, match="guardrails.yaml"):
        charger_limite("l", tmp_path / "absent.yaml")
