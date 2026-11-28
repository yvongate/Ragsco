"""Story 3.1 (backend) : migration 0011, création de Session, enregistrement d'une question et flux SSE.

Aucun appel réseau : le port `PipelineReponse` est remplacé par un faux (`tests/fakes/pipeline_reponse_faux.py`).
Les requêtes de l'application passent par le rôle applicatif `ragsco_app` sur une vraie base Postgres de test.
"""

import asyncio
import inspect
import json
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import psycopg
import pytest
from psycopg.rows import dict_row

from app.core.config import Settings
from app.core.deps import creer_pool
from app.migrate import appliquer_migrations
from app.modules.chat import service as chat_service
from app.modules.chat.pipeline import PipelineReel
from app.modules.sessions import repository, service
from app.openapi_export import construire_schema
from app.ports.pipeline_reponse import DemandeReponse, EvenementSSE
from tests.fakes.pipeline_reponse_faux import PipelineFaux, evenements_simples
from tests.test_profil_auth import (  # noqa: F401  (fixtures réutilisées)
    auth,
    base_migree,
    claims,
    cle_ec,
    cle_rsa,
    construire,
    lire,
)
from tests.test_roles import ADMIN, jeton_github

URL = "/api/v1/sessions"
QUESTION = "Qu'est-ce qu'un routeur ?"
EMAIL_ETUDIANT = "etudiant@exemple.fr"
EMAIL_AUTRE = "autre@exemple.fr"


# --------------------------------------------------------------------------- fixtures et aides


@pytest.fixture
def fabrique(construire, cle_ec, base_migree):
    """Construit un banc (client, jetons, faux pipeline) ; `pipeline=None` garde le pipeline par défaut."""

    def _fabriquer(pipeline="faux", **surcharges):
        faux = PipelineFaux() if pipeline == "faux" else pipeline
        kwargs = {"pipeline": faux} if faux is not None else {}
        client, app = construire(
            app_kwargs=kwargs, ADMIN_EMAIL=ADMIN, SSE_MAINTIEN_SECONDES=surcharges.pop("maintien", "0.1"), **surcharges
        )
        entetes = {
            "admin": auth(jeton_github(cle_ec)),
            "etudiant": auth(jeton_github(cle_ec, email=EMAIL_ETUDIANT)),
            "autre": auth(jeton_github(cle_ec, email=EMAIL_AUTRE)),
        }
        for e in entetes.values():
            assert client.post("/api/v1/me", headers=e).status_code == 201
        return SimpleNamespace(
            client=client, app=app, pipeline=faux, dsn=base_migree[0], dsn_app=base_migree[1], **entetes
        )

    return _fabriquer


@pytest.fixture
def banc(fabrique):
    return fabrique()


def profil_id(dsn, email):
    return lire(dsn, "SELECT id FROM profils WHERE email = %s", (email,))[0][0]


def creer(banc, entetes=None) -> str:
    r = banc.client.post(URL, headers=entetes or banc.etudiant)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def envoyer(banc, session_id, contenu=QUESTION, cmid=None, entetes=None, corps=None):
    corps = corps if corps is not None else {"client_message_id": str(cmid or uuid.uuid4()), "contenu": contenu}
    return banc.client.post(
        f"{URL}/{session_id}/messages", json=corps, headers=entetes or banc.etudiant
    )


def messages(dsn, session_id):
    return lire(
        dsn,
        "SELECT role, contenu, statut, client_message_id, message_utilisateur_id, id FROM messages "
        "WHERE session_id = %s ORDER BY cree_le, id",
        (session_id,),
    )


def session_en_base(dsn, session_id):
    return lire(dsn, "SELECT titre, cree_le, maj_le, proprietaire_id FROM sessions WHERE id = %s", (session_id,))[0]


def nb(dsn, table):
    return lire(dsn, f"SELECT count(*) FROM {table}")[0][0]


def trames(texte):
    """Blocs séparés par une ligne vide, hors commentaires de maintien de connexion."""
    return [b for b in texte.split("\n\n") if b and not b.startswith(":")]


def analyser(bloc):
    lignes = bloc.split("\n")
    assert lignes[0].startswith("event: ") and lignes[1].startswith("data: ") and len(lignes) == 2, bloc
    return lignes[0][7:], json.loads(lignes[1][6:])


# --------------------------------------------------------------------------- migration 0011


def test_migration_0011_tables_colonnes_contraintes(base_migree):
    dsn, _ = base_migree
    assert ("0014",) in lire(dsn, "SELECT version FROM schema_migrations ORDER BY 1")
    colonnes = {}
    for table, colonne, type_, nul, defaut in lire(
        dsn,
        "SELECT table_name, column_name, data_type, is_nullable, column_default FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name IN ('sessions', 'messages')",
    ):
        colonnes[(table, colonne)] = (type_, nul)
    assert colonnes == {
        ("sessions", "id"): ("uuid", "NO"),
        ("sessions", "proprietaire_id"): ("uuid", "NO"),
        ("sessions", "titre"): ("text", "YES"),
        ("sessions", "cree_le"): ("timestamp with time zone", "NO"),
        ("sessions", "maj_le"): ("timestamp with time zone", "NO"),
        ("sessions", "resume"): ("text", "YES"),  # migration 0018 (story 4.3)
        ("sessions", "resume_jusqu_au_message_id"): ("uuid", "YES"),
        ("sessions", "version_resume"): ("integer", "NO"),
        ("messages", "id"): ("uuid", "NO"),
        ("messages", "session_id"): ("uuid", "NO"),
        ("messages", "role"): ("text", "NO"),
        ("messages", "contenu"): ("text", "NO"),
        ("messages", "statut"): ("text", "NO"),
        ("messages", "client_message_id"): ("uuid", "YES"),
        ("messages", "message_utilisateur_id"): ("uuid", "YES"),
        ("messages", "cree_le"): ("timestamp with time zone", "NO"),
        ("messages", "decision"): ("text", "YES"),
        ("messages", "issue"): ("text", "YES"),
        ("messages", "web_non_consulte"): ("boolean", "NO"),  # migration 0014 (story 3.11)
        ("messages", "remplace_message_id"): ("uuid", "YES"),  # migration 0015 (story 3.12)
        ("messages", "est_enonce"): ("boolean", "NO"),  # migration 0028 (story 9.4)
        ("messages", "est_quiz"): ("boolean", "NO"),  # migration 0029 (story 9.6)
        ("messages", "masquee"): ("boolean", "NO"),
        ("messages", "evaluation"): ("text", "YES"),
        ("messages", "rang"): ("bigint", "NO"),  # migration 0018 (story 4.3)
        ("messages", "motif_retrait"): ("text", "YES"),  # migration 0022 (story 5.6)
        ("messages", "sujet_sensible"): ("boolean", "NO"),  # migration 0023 (story 5.5)
    }
    # `sources_citees` est créée par la migration 0013 (story 3.8), pas par la 0011.
    assert lire(dsn, "SELECT count(*) FROM pg_tables WHERE tablename = 'sources_citees'")[0][0] == 1
    index = lire(dsn, "SELECT indexdef FROM pg_indexes WHERE indexname = 'messages_session_client_message_unique'")
    assert len(index) == 1
    assert "UNIQUE" in index[0][0] and "(session_id, client_message_id)" in index[0][0]
    assert "client_message_id IS NOT NULL" in index[0][0]


def test_migration_0011_contraintes_de_valeurs_et_cascade(base_migree):
    dsn, _ = base_migree
    with psycopg.connect(dsn, autocommit=True) as c:
        profil = uuid.uuid4()
        c.execute("INSERT INTO profils (id, email) VALUES (%s, 'a@example.com')", (profil,))
        session = c.execute("INSERT INTO sessions (proprietaire_id) VALUES (%s) RETURNING id", (profil,)).fetchone()[0]
        question = c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) "
            "VALUES (%s, 'utilisateur', 'q', 'ok', %s) RETURNING id",
            (session, uuid.uuid4()),
        ).fetchone()[0]
        c.execute(
            "INSERT INTO messages (session_id, role, statut, message_utilisateur_id) "
            "VALUES (%s, 'assistant', 'en_generation', %s)",
            (session, question),
        )
        assert c.execute("SELECT contenu FROM messages WHERE role = 'assistant'").fetchone()[0] == ""
        for role, statut, cmid, lien in (
            ("systeme", "ok", None, question),  # rôle hors liste
            ("assistant", "inconnu", None, question),  # statut hors liste
            ("assistant", "ok", uuid.uuid4(), question),  # client_message_id interdit pour un message assistant
            ("assistant", "ok", None, None),  # une réponse est liée à sa question
            ("utilisateur", "ok", None, None),  # une question porte son client_message_id
            ("utilisateur", "ok", uuid.uuid4(), question),  # une question n'est liée à aucune question
        ):
            with pytest.raises(psycopg.errors.CheckViolation):
                c.execute(
                    "INSERT INTO messages (session_id, role, statut, client_message_id, message_utilisateur_id) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (session, role, statut, cmid, lien),
                )
        for statut in ("en_generation", "ok", "retiree", "interrompue", "erreur"):
            c.execute(
                "INSERT INTO messages (session_id, role, statut, message_utilisateur_id) VALUES (%s, 'assistant', %s, %s)",
                (session, statut, question),
            )
        # `client_message_id` unique par Session (partiel) ; plusieurs messages assistant sans identifiant possibles.
        cmid = uuid.uuid4()
        c.execute("INSERT INTO messages (session_id, role, statut, client_message_id) VALUES (%s, 'utilisateur', 'ok', %s)", (session, cmid))
        with pytest.raises(psycopg.errors.UniqueViolation):
            c.execute("INSERT INTO messages (session_id, role, statut, client_message_id) VALUES (%s, 'utilisateur', 'ok', %s)", (session, cmid))
        autre = c.execute("INSERT INTO sessions (proprietaire_id) VALUES (%s) RETURNING id", (profil,)).fetchone()[0]
        c.execute("INSERT INTO messages (session_id, role, statut, client_message_id) VALUES (%s, 'utilisateur', 'ok', %s)", (autre, cmid))
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            c.execute("INSERT INTO sessions (proprietaire_id) VALUES (%s)", (uuid.uuid4(),))
        # ON DELETE CASCADE : profil -> sessions -> messages.
        c.execute("DELETE FROM profils WHERE id = %s", (profil,))
        assert c.execute("SELECT (SELECT count(*) FROM sessions), (SELECT count(*) FROM messages)").fetchone() == (0, 0)


def test_migration_0011_droits_du_role_applicatif(base_migree):
    dsn, dsn_app = base_migree
    with psycopg.connect(dsn, autocommit=True) as c:
        profil = uuid.uuid4()
        c.execute("INSERT INTO profils (id, email) VALUES (%s, 'a@example.com')", (profil,))
    with psycopg.connect(dsn_app, autocommit=True) as c:
        session = c.execute("INSERT INTO sessions (proprietaire_id) VALUES (%s) RETURNING id", (profil,)).fetchone()[0]
        question = c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) "
            "VALUES (%s, 'utilisateur', 'q', 'ok', gen_random_uuid()) RETURNING id",
            (session,),
        ).fetchone()[0]
        message = c.execute(
            "INSERT INTO messages (session_id, role, statut, message_utilisateur_id) "
            "VALUES (%s, 'assistant', 'en_generation', %s) RETURNING id",
            (session, question),
        ).fetchone()[0]
        c.execute("UPDATE sessions SET titre = 't', maj_le = now() WHERE id = %s", (session,))
        c.execute("UPDATE messages SET contenu = 'x', statut = 'ok' WHERE id = %s", (message,))
        # Trigger : une réponse finalisée et une question ne se modifient plus ; pas de retour à `en_generation`.
        for requete in (
            f"UPDATE messages SET contenu = 'y' WHERE id = '{message}'",
            f"UPDATE messages SET statut = 'en_generation' WHERE id = '{message}'",
            f"UPDATE messages SET statut = 'erreur' WHERE id = '{message}'",
            f"UPDATE messages SET contenu = 'y' WHERE id = '{question}'",
            f"UPDATE messages SET statut = 'erreur' WHERE id = '{question}'",
        ):
            with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
                c.execute(requete)
        neuf = c.execute(
            "INSERT INTO messages (session_id, role, statut, message_utilisateur_id) "
            "VALUES (%s, 'assistant', 'en_generation', %s) RETURNING id",
            (session, question),
        ).fetchone()[0]
        for requete in (  # rester `en_generation` (même avec un texte) est refusé
            f"UPDATE messages SET contenu = 'partiel' WHERE id = '{neuf}'",
            f"UPDATE messages SET statut = 'en_generation', contenu = 'z' WHERE id = '{neuf}'",
        ):
            with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
                c.execute(requete)
        c.execute(f"UPDATE messages SET statut = 'interrompue', contenu = 'partiel' WHERE id = '{neuf}'")
        interdits = (
            "UPDATE sessions SET proprietaire_id = gen_random_uuid()",
            "UPDATE sessions SET cree_le = now()",
            "UPDATE sessions SET id = gen_random_uuid()",
            "UPDATE messages SET session_id = gen_random_uuid()",
            "UPDATE messages SET role = 'utilisateur'",
            "UPDATE messages SET client_message_id = gen_random_uuid()",
            "UPDATE messages SET message_utilisateur_id = id",
            "UPDATE messages SET cree_le = now()",
            # `DELETE FROM sessions` est autorisé depuis la migration 0020 (story 4.7) ; messages et sources : jamais en direct.
            "DELETE FROM messages",
            "TRUNCATE messages",
            "CREATE TABLE intruse (x int)",
            "ALTER TABLE sessions ADD COLUMN y int",
        )
        for requete in interdits:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(requete)


def test_migration_0011_rls_refuse_anon_et_authenticated(base_vierge):
    with psycopg.connect(base_vierge, autocommit=True) as admin:
        for role in ("anon", "authenticated"):
            admin.execute(
                f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') "
                f"THEN CREATE ROLE {role} NOLOGIN; END IF; END $$"
            )
    appliquer_migrations(base_vierge)
    with psycopg.connect(base_vierge, autocommit=True) as admin:
        assert dict(
            admin.execute(
                "SELECT relname, relrowsecurity FROM pg_class WHERE relname IN ('sessions', 'messages')"
            ).fetchall()
        ) == {"sessions": True, "messages": True}
        assert admin.execute(
            "SELECT DISTINCT unnest(roles)::text FROM pg_policies WHERE tablename IN ('sessions', 'messages')"
        ).fetchall() == [("ragsco_app",)]
        profil = uuid.uuid4()
        admin.execute("INSERT INTO profils (id, email) VALUES (%s, 'a@example.com')", (profil,))
        session = admin.execute("INSERT INTO sessions (proprietaire_id) VALUES (%s) RETURNING id", (profil,)).fetchone()[0]
        admin.execute(
            "INSERT INTO messages (session_id, role, statut, client_message_id) VALUES (%s, 'utilisateur', 'ok', %s)",
            (session, uuid.uuid4()),
        )
        for role in ("anon", "authenticated"):
            for table in ("sessions", "messages"):
                admin.execute(f"SET ROLE {role}")
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    admin.execute(f"SELECT * FROM {table}")
                admin.execute("RESET ROLE")
                admin.execute(f"GRANT SELECT ON {table} TO {role}")
                admin.execute(f"SET ROLE {role}")
                assert admin.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0  # RLS sans politique
                admin.execute("RESET ROLE")
                admin.execute(f"REVOKE SELECT ON {table} FROM {role}")


# --------------------------------------------------------------------------- création de Session


def test_creation_de_session_201_proprietaire_du_jeton(banc):
    etudiant = profil_id(banc.dsn, EMAIL_ETUDIANT)
    autre = profil_id(banc.dsn, EMAIL_AUTRE)
    # Un corps éventuel est ignoré : le propriétaire vient toujours du jeton.
    r = banc.client.post(URL, json={"proprietaire_id": str(autre), "titre": "pirate"}, headers=banc.etudiant)
    assert r.status_code == 201, r.text
    corps = r.json()
    assert set(corps) == {"id", "titre", "cree_le"} and corps["titre"] is None and corps["cree_le"]
    titre, cree_le, maj_le, proprietaire = session_en_base(banc.dsn, corps["id"])
    assert proprietaire == etudiant and titre is None and maj_le == cree_le
    assert nb(banc.dsn, "messages") == 0
    r = banc.client.post(URL, headers=banc.etudiant)
    assert r.status_code == 201 and r.json()["id"] != corps["id"]


def test_creation_de_session_administrateur_desactive_et_sans_jeton(banc):
    r = banc.client.post(URL, headers=banc.admin)
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE", r.text
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("UPDATE profils SET actif = false WHERE email = %s", (EMAIL_ETUDIANT,))
    r = banc.client.post(URL, headers=banc.etudiant)
    assert r.status_code == 403 and r.json()["code"] == "COMPTE_DESACTIVE", r.text
    assert banc.client.post(URL).status_code == 401
    assert nb(banc.dsn, "sessions") == 0


# --------------------------------------------------------------------------- création atomique des deux messages


def test_deux_messages_crees_et_visibles_avant_l_ouverture_du_flux(fabrique):
    etat = {}

    def observer(demande):
        # Le flux est ouvert : la transaction des deux messages est déjà validée (autre connexion).
        etat["messages"] = messages(banc.dsn, demande.session_id)

    banc = fabrique(PipelineFaux(avant=observer))
    session_id = creer(banc)
    cmid = uuid.uuid4()
    r = envoyer(banc, session_id, f"  {QUESTION}  \n", cmid=cmid)
    assert r.status_code == 200, r.text
    (role_q, contenu_q, statut_q, cm_q, lien_q, id_q), (role_a, contenu_a, statut_a, cm_a, lien_a, id_a) = etat["messages"]
    assert (role_q, contenu_q, statut_q, cm_q, lien_q) == ("utilisateur", QUESTION, "ok", cmid, None)
    assert (role_a, contenu_a, statut_a, cm_a, lien_a) == ("assistant", "", "en_generation", None, id_q)
    demande = banc.pipeline.appels[0]
    assert (demande.question, str(demande.session_id), demande.message_utilisateur_id, demande.message_assistant_id) == (
        QUESTION, session_id, id_q, id_a,
    )
    assert demande.proprietaire_id == profil_id(banc.dsn, EMAIL_ETUDIANT)
    # À la fin du flux, la réponse est finalisée (jetons concaténés).
    assert [m[:3] for m in messages(banc.dsn, session_id)] == [
        ("utilisateur", QUESTION, "ok"),
        ("assistant", "Bonjour monde", "ok"),
    ]


def test_echec_en_cours_de_transaction_n_ecrit_rien(banc, monkeypatch):
    session_id = creer(banc)
    avant = session_en_base(banc.dsn, session_id)

    async def panne(*args, **kwargs):
        raise RuntimeError("panne simulée")

    monkeypatch.setattr(repository, "inserer_message_assistant", panne)
    r = envoyer(banc, session_id)
    assert r.status_code == 500
    assert nb(banc.dsn, "messages") == 0  # la question n'est pas restée seule
    assert session_en_base(banc.dsn, session_id) == avant  # ni titre, ni maj_le
    assert banc.pipeline.appels == []


# --------------------------------------------------------------------------- titre et maj_le


@pytest.mark.parametrize(
    ("texte", "attendu"),
    [
        ("Court", "Court"),
        ("a" * 60, "a" * 60),
        ("mot " * 15 + "fin", ("mot " * 15).rstrip()),  # 63 caractères : coupé au dernier mot entier
        ("x" * 59 + " yyyy", "x" * 59),  # le mot dépasse la limite : coupé avant
        ("y" * 80, "y" * 60),  # aucun espace : coupe franche
        ("a" * 59 + " b", "a" * 59),  # 61 caractères : « b » dépasse -> coupé avant
        ("un  deux\n\ttrois", "un deux trois"),  # espaces réduits
        ("é" * 61, "é" * 60),
    ],
)
def test_titre_depuis_question(texte, attendu):
    titre = service.titre_depuis_question(texte)
    assert titre == attendu and len(titre) <= 60


def test_titre_pose_a_la_premiere_question_puis_conserve_et_maj_le(banc):
    session_id = creer(banc)
    _, cree_le, maj_0, _ = session_en_base(banc.dsn, session_id)
    longue = "Pouvez-vous m'expliquer en détail comment fonctionne le protocole TCP et sa poignée de main ?"
    assert envoyer(banc, session_id, longue).status_code == 200
    titre, _, maj_1, _ = session_en_base(banc.dsn, session_id)
    assert titre == "Pouvez-vous m'expliquer en détail comment fonctionne le" and len(titre) <= 60
    assert longue.startswith(titre) and maj_1 > maj_0
    assert envoyer(banc, session_id, "Et UDP ?").status_code == 200
    titre_2, _, maj_2, _ = session_en_base(banc.dsn, session_id)
    assert titre_2 == titre and maj_2 > maj_1
    assert nb(banc.dsn, "messages") == 4


# --------------------------------------------------------------------------- validation d'entrée


@pytest.mark.parametrize(
    "contenu",
    ["", " ", "   \n\t  ", "\x00", "a\x00b", "\u200b", "\u200c\u200d\u2060", "\ufeff", "\u00a0\u2003\u3000 \u200b"],
)
def test_contenu_vide_ou_invalide_422_sans_ecriture(banc, contenu):
    session_id = creer(banc)
    r = envoyer(banc, session_id, contenu)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE", r.text
    assert nb(banc.dsn, "messages") == 0 and session_en_base(banc.dsn, session_id)[0] is None
    assert banc.pipeline.appels == []


def test_longueur_2000_acceptee_2001_refusee(banc):
    session_id = creer(banc)
    assert envoyer(banc, session_id, "a" * 2000).status_code == 200
    assert messages(banc.dsn, session_id)[0][1] == "a" * 2000
    assert envoyer(banc, session_id, "é" * 2000 + "  \n").status_code == 200  # espaces de bord non comptés
    assert nb(banc.dsn, "messages") == 4
    r = envoyer(banc, session_id, "a" * 2001)
    assert r.status_code == 422 and r.json()["code"] == "QUESTION_TROP_LONGUE" and r.json()["request_id"], r.text
    assert nb(banc.dsn, "messages") == 4 and len(banc.pipeline.appels) == 2


@pytest.mark.parametrize(
    "corps",
    [
        {},
        {"contenu": QUESTION},
        {"client_message_id": str(uuid.uuid4())},
        {"client_message_id": "pas-un-uuid", "contenu": QUESTION},
        {"client_message_id": str(uuid.uuid4()), "contenu": 42},
        {"client_message_id": str(uuid.uuid4()), "contenu": None},
        {"client_message_id": str(uuid.uuid4()), "contenu": QUESTION, "role": "assistant"},
    ],
)
def test_corps_invalide_422_sans_ecriture(banc, corps):
    session_id = creer(banc)
    r = envoyer(banc, session_id, corps=corps)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE", r.text
    assert nb(banc.dsn, "messages") == 0


# --------------------------------------------------------------------------- second envoi


def test_second_envoi_du_meme_client_message_id_autre_contenu_422_sans_ligne(banc):
    # Story 3.13 : la règle `409` de la story 3.1 est remplacée (même contenu : rejeu, test_renvoi_pannes_interruption ;
    # autre contenu : 422 sans effet).
    session_id = creer(banc)
    cmid = uuid.uuid4()
    assert envoyer(banc, session_id, QUESTION, cmid=cmid).status_code == 200
    avant = (messages(banc.dsn, session_id), session_en_base(banc.dsn, session_id))
    r = envoyer(banc, session_id, "Un autre texte", cmid=cmid)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE", r.text
    assert (messages(banc.dsn, session_id), session_en_base(banc.dsn, session_id)) == avant  # même maj_le
    assert len(banc.pipeline.appels) == 1
    # Le même identifiant dans une autre Session est accepté.
    autre = creer(banc)
    assert envoyer(banc, autre, QUESTION, cmid=cmid).status_code == 200


def test_envois_simultanes_du_meme_client_message_id(fabrique):
    banc = fabrique(PipelineFaux(delai=0.5))  # la première génération dure encore quand la seconde est examinée (409)
    session_id = creer(banc)
    cmid = uuid.uuid4()
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuts = sorted(
            f.result().status_code
            for f in [pool.submit(envoyer, banc, session_id, QUESTION, cmid) for _ in range(2)]
        )
    assert statuts == [200, 409]
    assert [m[0] for m in messages(banc.dsn, session_id)] == ["utilisateur", "assistant"]


# --------------------------------------------------------------------------- isolation par propriétaire


def test_session_d_autrui_inconnue_ou_mal_formee_404_identique(banc):
    session_id = creer(banc)
    avant = session_en_base(banc.dsn, session_id)
    corps_vus = []
    for identifiant in (session_id, uuid.uuid4(), "pas-un-uuid", "123"):
        r = envoyer(banc, identifiant, entetes=banc.autre)
        assert r.status_code == 404 and r.json()["code"] == "SESSION_INTROUVABLE", r.text
        corps_vus.append({k: v for k, v in r.json().items() if k != "request_id"})
    assert all(c == corps_vus[0] for c in corps_vus)
    assert nb(banc.dsn, "messages") == 0 and session_en_base(banc.dsn, session_id) == avant  # titre et maj_le intacts
    assert banc.pipeline.appels == []
    # Le propriétaire, lui, y accède.
    assert envoyer(banc, session_id).status_code == 200


def test_repository_exige_le_proprietaire_dans_chaque_requete(banc):
    # Exceptions : la maintenance globale `reclasser_generations_orphelines` (aucune Session ciblée) et la purge des
    # citations d'un Document supprimé `purger_citations_document` (story 3.14 : ciblée par Document, jamais par propriétaire).
    fonctions = [
        f
        for n, f in inspect.getmembers(repository, inspect.iscoroutinefunction)
        if not n.startswith("_") and n not in ("reclasser_generations_orphelines", "purger_citations_document")
    ]
    assert fonctions and all("proprietaire_id" in inspect.signature(f).parameters for f in fonctions)

    session_id = uuid.UUID(creer(banc))
    intrus = uuid.uuid4()

    async def scenario():
        async with await psycopg.AsyncConnection.connect(banc.dsn_app, row_factory=dict_row, autocommit=True) as c:
            assert not await repository.toucher_session(c, session_id, intrus, "titre")
            assert await repository.inserer_message_utilisateur(c, session_id, intrus, uuid.uuid4(), "q") is None
            proprietaire = profil_id(banc.dsn, EMAIL_ETUDIANT)
            q = await repository.inserer_message_utilisateur(c, session_id, proprietaire, uuid.uuid4(), "q")
            assert q is not None
            assert await repository.inserer_message_assistant(c, session_id, intrus, q) is None
            a = await repository.inserer_message_assistant(c, session_id, proprietaire, q)
            assert not await repository.finaliser_message_assistant(c, a, intrus, "ok", "x")
            assert await repository.finaliser_message_assistant(c, a, proprietaire, "ok", "x")
            assert not await repository.finaliser_message_assistant(c, a, proprietaire, "erreur", "y")  # déjà finalisé

    asyncio.run(scenario())
    assert [m[2] for m in messages(banc.dsn, session_id)] == ["ok", "ok"]
    assert session_en_base(banc.dsn, session_id)[0] is None


# --------------------------------------------------------------------------- Étudiant seulement


def test_envoi_reserve_a_l_etudiant_actif(banc):
    session_id = creer(banc)
    r = envoyer(banc, session_id, entetes=banc.admin)
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE", r.text
    assert banc.client.post(
        f"{URL}/{session_id}/messages", json={"client_message_id": str(uuid.uuid4()), "contenu": QUESTION}
    ).status_code == 401
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("UPDATE profils SET actif = false WHERE email = %s", (EMAIL_ETUDIANT,))
    r = envoyer(banc, session_id)
    assert r.status_code == 403 and r.json()["code"] == "COMPTE_DESACTIVE", r.text
    assert nb(banc.dsn, "messages") == 0 and banc.pipeline.appels == []


# --------------------------------------------------------------------------- flux SSE


def test_flux_sse_en_tetes_et_format(fabrique):
    banc = fabrique(PipelineFaux([
        EvenementSSE("etape", {"cle": "recherche"}),
        EvenementSSE("jeton", {"texte": "Réponse é\n2"}),
        EvenementSSE("fin", {"message_id": "x"}),
    ]))
    r = envoyer(banc, creer(banc))
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["cache-control"] == "no-cache" and r.headers["x-accel-buffering"] == "no"
    assert r.headers["x-request-id"]
    evenements = [analyser(b) for b in trames(r.text)]
    assert evenements == [
        ("etape", {"cle": "recherche"}),
        ("jeton", {"texte": "Réponse é\n2"}),  # le saut de ligne reste échappé dans le JSON
        ("fin", {"message_id": "x"}),
    ]
    assert "Réponse é" in r.text  # UTF-8 conservé


def test_flux_sse_maintien_de_connexion_pendant_les_attentes(fabrique):
    banc = fabrique(PipelineFaux(delai=0.45), maintien="0.1")
    r = envoyer(banc, creer(banc))
    assert r.status_code == 200
    assert r.text.count(": keep-alive\n\n") >= 3
    assert [analyser(b)[0] for b in trames(r.text)] == ["jeton", "jeton", "fin"]
    # Aucun commentaire quand le flux est plus rapide que le délai.
    rapide = fabrique(PipelineFaux(), maintien="30")
    assert ": keep-alive" not in envoyer(rapide, creer(rapide)).text


def test_delai_de_maintien_par_defaut_de_10_secondes(faire_settings):
    assert faire_settings().sse_maintien_secondes == 10.0
    assert faire_settings(SSE_MAINTIEN_SECONDES="2.5").sse_maintien_secondes == 2.5
    with pytest.raises(ValueError):
        faire_settings(SSE_MAINTIEN_SECONDES="0")


def test_evenement_erreur_finalise_le_message_en_erreur(fabrique):
    banc = fabrique(PipelineFaux([
        EvenementSSE("jeton", {"texte": "début"}),
        EvenementSSE("erreur", {"type": "panne", "code": "FOURNISSEUR_IA_INDISPONIBLE"}),
    ]))
    session_id = creer(banc)
    r = envoyer(banc, session_id)
    assert [analyser(b)[0] for b in trames(r.text)] == ["jeton", "erreur"]
    assert [m[:3] for m in messages(banc.dsn, session_id)] == [
        ("utilisateur", QUESTION, "ok"),
        ("assistant", "début", "erreur"),
    ]  # la question reste enregistrée


@pytest.mark.parametrize("evenements", [[EvenementSSE("jeton", {"texte": "a"})], []])
def test_pipeline_sans_fin_ni_erreur_ou_en_panne_donne_un_message_erreur(fabrique, evenements, caplog):
    caplog.set_level(logging.DEBUG)
    banc = fabrique(PipelineFaux(evenements, panne=RuntimeError("SECRET-PANNE")))
    session_id = creer(banc)
    r = envoyer(banc, session_id, "QUESTION-SECRETE-XYZ")
    assert r.status_code == 200
    evenement = analyser(trames(r.text)[-1])
    assert evenement == ("erreur", {"type": "panne", "code": "ERREUR_INTERNE"})
    assert messages(banc.dsn, session_id)[1][2] == "erreur"
    # Journaux : ni le texte de la question, ni le message de l'exception.
    for enregistrement in caplog.records:
        texte = enregistrement.getMessage() + str(vars(enregistrement))
        assert "QUESTION-SECRETE-XYZ" not in texte and "SECRET-PANNE" not in texte


def test_pipeline_par_defaut_est_le_pipeline_reel(fabrique):
    # Story 3.2 : le pipeline minimal est remplacé ; le flux réel est testé dans test_recherche_generation.py
    # (avec des faux : aucun fournisseur n'est appelé ici).
    banc = fabrique(pipeline=None)
    assert isinstance(banc.app.state.pipeline, PipelineReel)


# --------------------------------------------------------------------------- contrat OpenAPI


def test_contrat_openapi_des_routes():
    schema = construire_schema()
    creation = schema["paths"]["/api/v1/sessions"]["post"]
    assert "201" in creation["responses"] and "requestBody" not in creation
    assert creation["responses"]["201"]["content"]["application/json"]["schema"]["$ref"].endswith("/SessionReponse")
    assert set(schema["components"]["schemas"]["SessionReponse"]["properties"]) == {"id", "titre", "cree_le"}
    envoi = schema["paths"]["/api/v1/sessions/{session_id}/messages"]["post"]
    assert {"200", "401", "403", "404", "409", "422", "503"} <= set(envoi["responses"])
    assert "text/event-stream" in envoi["responses"]["200"]["content"]
    assert set(schema["components"]["schemas"]["QuestionEntree"]["properties"]) == {"client_message_id", "contenu", "pii_confirmee"}  # story 5.4
