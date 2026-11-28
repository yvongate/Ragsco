"""Story 1.8 (backend) : migration 0004, information_vue dans le profil, POST /api/v1/me/information-vue."""

import logging
import shutil
import tempfile
import uuid
from pathlib import Path

import psycopg
import pytest

from app.core.deps import profil_actif
from app.migrate import DOSSIER_PAR_DEFAUT, appliquer_migrations
from tests.test_profil_auth import (  # noqa: F401  (fixtures réutilisées)
    auth,
    base_migree,
    claims,
    cle_ec,
    cle_rsa,
    client,
    construire,
    lire,
)

URL = "/api/v1/me/information-vue"


def creer(client, cle_ec):
    identifiant = uuid.uuid4()
    jeton = cle_ec.signer(claims(identifiant, email=f"{identifiant.hex[:8]}@example.com"))
    r = client.post("/api/v1/me", headers=auth(jeton))
    assert r.status_code == 201
    return identifiant, jeton


def date_de(dsn, identifiant):
    return lire(dsn, "SELECT information_vue_le FROM profils WHERE id = %s", (identifiant,))[0][0]


# --------------------------------------------------------------------------- migration


def test_migration_0004_sur_base_peuplee(base_vierge):
    with tempfile.TemporaryDirectory() as tmp:
        for nom in ("0001_profils.sql", "0002_role_profils.sql", "0003_mode_affichage.sql"):
            shutil.copy(Path(DOSSIER_PAR_DEFAUT) / nom, tmp)
        appliquer_migrations(base_vierge, Path(tmp))
    with psycopg.connect(base_vierge, autocommit=True) as c:
        for i in range(3):
            c.execute("INSERT INTO profils (id, email) VALUES (%s, %s)", (uuid.uuid4(), f"e{i}@x.fr"))
    assert appliquer_migrations(base_vierge) == [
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
    assert lire(base_vierge, "SELECT DISTINCT information_vue_le FROM profils") == [(None,)]
    colonne = lire(
        base_vierge,
        "SELECT is_nullable, data_type, column_default FROM information_schema.columns "
        "WHERE table_name = 'profils' AND column_name = 'information_vue_le'",
    )[0]
    assert colonne == ("YES", "timestamp with time zone", None)


def test_role_applicatif_modifie_la_colonne_et_rien_d_autre(base_migree):
    _, dsn_app = base_migree
    with psycopg.connect(dsn_app, autocommit=True) as c:
        c.execute("INSERT INTO profils (id, email) VALUES (%s, 'a@x.fr')", (uuid.uuid4(),))
        c.execute("UPDATE profils SET information_vue_le = now()")
        assert c.execute("SELECT information_vue_le FROM profils").fetchone()[0] is not None
        for colonne, valeur in (("role", "administrateur"), ("id", str(uuid.uuid4()))):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(f"UPDATE profils SET {colonne} = %s", (valeur,))


# --------------------------------------------------------------------------- profil


def test_post_get_patch_renvoient_information_vue_sans_date(client, cle_ec):
    identifiant = uuid.uuid4()
    jeton = cle_ec.signer(claims(identifiant))
    r = client.post("/api/v1/me", headers=auth(jeton))
    assert r.status_code == 201 and r.json()["information_vue"] is False
    assert client.post("/api/v1/me", headers=auth(jeton)).json()["information_vue"] is False
    assert client.get("/api/v1/me", headers=auth(jeton)).json()["information_vue"] is False
    patch = client.patch("/api/v1/me", json={"mode_affichage": "clair"}, headers=auth(jeton))
    assert patch.json()["information_vue"] is False

    assert client.post(URL, headers=auth(jeton)).status_code == 204
    for reponse in (
        client.post("/api/v1/me", headers=auth(jeton)),
        client.get("/api/v1/me", headers=auth(jeton)),
        client.patch("/api/v1/me", json={"mode_affichage": "sombre"}, headers=auth(jeton)),
    ):
        corps = reponse.json()
        assert corps["information_vue"] is True
        assert "information_vue_le" not in corps


# --------------------------------------------------------------------------- route


def test_premiere_fois_204_sans_corps(client, cle_ec, base_migree):
    identifiant, jeton = creer(client, cle_ec)
    assert date_de(base_migree[0], identifiant) is None
    r = client.post(URL, headers=auth(jeton))
    assert r.status_code == 204 and r.content == b""
    assert date_de(base_migree[0], identifiant) is not None


def test_idempotence_la_date_ne_change_pas(client, cle_ec, base_migree):
    identifiant, jeton = creer(client, cle_ec)
    client.post(URL, headers=auth(jeton))
    premiere = date_de(base_migree[0], identifiant)
    r = client.post(URL, headers=auth(jeton))
    assert r.status_code == 204
    assert date_de(base_migree[0], identifiant) == premiere


def test_administrateur_204(client, cle_ec, base_migree):
    identifiant, jeton = creer(client, cle_ec)
    with psycopg.connect(base_migree[0], autocommit=True) as admin:
        admin.execute("UPDATE profils SET role = 'administrateur' WHERE id = %s", (identifiant,))
    assert client.get("/api/v1/me", headers=auth(jeton)).json()["role"] == "administrateur"
    assert client.post(URL, headers=auth(jeton)).status_code == 204
    assert client.post(URL, headers=auth(jeton)).status_code == 204


def test_sans_jeton_ou_jeton_invalide_401(client):
    for entetes in ({}, {"Authorization": "Bearer x"}):
        r = client.post(URL, headers=entetes)
        assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"


def test_profil_absent_401_sans_ecriture(client, cle_ec, base_migree):
    r = client.post(URL, headers=auth(cle_ec.signer(claims())))
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
    assert lire(base_migree[0], "SELECT count(*) FROM profils")[0][0] == 0


def test_desactive_403_sans_ecriture(client, cle_ec, base_migree):
    identifiant, jeton = creer(client, cle_ec)
    with psycopg.connect(base_migree[0], autocommit=True) as admin:
        admin.execute("UPDATE profils SET actif = false")
    r = client.post(URL, headers=auth(jeton))
    assert r.status_code == 403 and r.json()["code"] == "COMPTE_DESACTIVE"
    assert date_de(base_migree[0], identifiant) is None


def test_isolation_entre_deux_profils(client, cle_ec, base_migree):
    a, jeton_a = creer(client, cle_ec)
    b, _ = creer(client, cle_ec)
    assert client.post(URL, headers=auth(jeton_a)).status_code == 204
    assert date_de(base_migree[0], a) is not None
    assert date_de(base_migree[0], b) is None


@pytest.mark.parametrize("variante", ["id_autre", "date", "role", "liste", "texte"])
def test_corps_ignore_et_aucun_identifiant_accepte(client, cle_ec, base_migree, variante):
    a, jeton_a = creer(client, cle_ec)
    b, _ = creer(client, cle_ec)
    corps = {
        "id_autre": {"id": str(b)},
        "date": {"information_vue_le": "2020-01-01T00:00:00Z"},
        "role": {"role": "administrateur"},
        "liste": [1],
        "texte": "texte",
    }[variante]
    r = client.post(URL, json=corps, headers=auth(jeton_a))
    assert r.status_code == 204
    assert date_de(base_migree[0], a).year != 2020
    assert date_de(base_migree[0], b) is None
    assert lire(base_migree[0], "SELECT count(*) FROM profils WHERE role = 'administrateur'")[0][0] == 0


def test_service_refuse_desactive_et_absent_sans_ecriture(client, cle_ec, base_migree):
    """`profil_actif` neutralisé : la clause `AND actif` du repository tient seule."""
    identifiant, jeton = creer(client, cle_ec)
    client.app.dependency_overrides[profil_actif] = lambda: {}
    try:
        with psycopg.connect(base_migree[0], autocommit=True) as admin:
            admin.execute("UPDATE profils SET actif = false")
        r = client.post(URL, headers=auth(jeton))
        assert r.status_code == 403 and r.json()["code"] == "COMPTE_DESACTIVE"
        assert date_de(base_migree[0], identifiant) is None
        r = client.post(URL, headers=auth(cle_ec.signer(claims())))
        assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
    finally:
        client.app.dependency_overrides.pop(profil_actif, None)


def test_ne_journalise_ni_email_ni_jeton(client, cle_ec, caplog):
    identifiant, jeton = creer(client, cle_ec)
    with caplog.at_level(logging.DEBUG):
        client.post(URL, headers=auth(jeton))
    texte = "\n".join(r.getMessage() + str(r.__dict__) for r in caplog.records)
    assert jeton not in texte and "@example.com" not in texte and str(identifiant) not in texte


# --------------------------------------------------------------------------- OpenAPI


def test_openapi_sans_corps(client):
    schema = client.app.openapi()
    operation = schema["paths"][URL]["post"]
    assert "requestBody" not in operation
    assert "204" in operation["responses"]
    assert {"401", "403"} <= set(operation["responses"])
    profil = schema["components"]["schemas"]["ProfilReponse"]["properties"]
    assert "information_vue" in profil and "information_vue_le" not in profil
