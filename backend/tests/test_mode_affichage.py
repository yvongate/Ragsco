"""Story 1.7a (backend) : migration 0003, mode_affichage dans le profil, PATCH /api/v1/me."""

import logging
import re
from typing import get_args
import shutil
import tempfile
import uuid
from pathlib import Path

import psycopg
import pytest

from app.core.deps import profil_actif
from app.migrate import DOSSIER_PAR_DEFAUT, appliquer_migrations
from app.modules.auth.schemas import ModeAffichage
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


def creer(client, cle_ec):
    identifiant = uuid.uuid4()
    jeton = cle_ec.signer(claims(identifiant, email=f"{identifiant.hex[:8]}@example.com"))
    r = client.post("/api/v1/me", headers=auth(jeton))
    assert r.status_code == 201
    return identifiant, jeton


def mode_de(dsn, identifiant):
    return lire(dsn, "SELECT mode_affichage FROM profils WHERE id = %s", (identifiant,))[0][0]


# --------------------------------------------------------------------------- migration


def test_migration_0003_sur_base_peuplee(base_vierge):
    with tempfile.TemporaryDirectory() as tmp:
        for nom in ("0001_profils.sql", "0002_role_profils.sql"):
            shutil.copy(Path(DOSSIER_PAR_DEFAUT) / nom, tmp)
        appliquer_migrations(base_vierge, Path(tmp))
    with psycopg.connect(base_vierge, autocommit=True) as c:
        for i in range(3):
            c.execute("INSERT INTO profils (id, email) VALUES (%s, %s)", (uuid.uuid4(), f"e{i}@x.fr"))
    assert appliquer_migrations(base_vierge) == [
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
    assert lire(base_vierge, "SELECT DISTINCT mode_affichage FROM profils") == [("systeme",)]
    colonne = lire(
        base_vierge,
        "SELECT is_nullable, column_default FROM information_schema.columns "
        "WHERE table_name = 'profils' AND column_name = 'mode_affichage'",
    )[0]
    assert colonne[0] == "NO" and "systeme" in colonne[1]
    with psycopg.connect(base_vierge, autocommit=True) as c:
        for valeur in ("clair", "sombre", "systeme"):
            c.execute("UPDATE profils SET mode_affichage = %s WHERE email = 'e0@x.fr'", (valeur,))
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("UPDATE profils SET mode_affichage = 'rose' WHERE email = 'e0@x.fr'")
        with pytest.raises(psycopg.errors.NotNullViolation):
            c.execute("UPDATE profils SET mode_affichage = NULL WHERE email = 'e0@x.fr'")


def test_role_applicatif_modifie_seulement_la_colonne_mode(base_migree):
    _, dsn_app = base_migree
    with psycopg.connect(dsn_app, autocommit=True) as c:
        c.execute("INSERT INTO profils (id, email) VALUES (%s, 'a@x.fr')", (uuid.uuid4(),))
        c.execute("UPDATE profils SET mode_affichage = 'sombre'")
        assert c.execute("SELECT mode_affichage FROM profils").fetchone()[0] == "sombre"
        for colonne, valeur in (("role", "administrateur"), ("id", str(uuid.uuid4()))):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(f"UPDATE profils SET {colonne} = %s", (valeur,))


# --------------------------------------------------------------------------- lecture


def test_post_et_get_renvoient_le_mode(client, cle_ec):
    _, jeton = creer(client, cle_ec)
    assert client.post("/api/v1/me", headers=auth(jeton)).json()["mode_affichage"] == "systeme"
    assert client.get("/api/v1/me", headers=auth(jeton)).json()["mode_affichage"] == "systeme"


# --------------------------------------------------------------------------- PATCH


@pytest.mark.parametrize("mode", ["clair", "sombre", "systeme"])
def test_patch_chaque_valeur(client, cle_ec, base_migree, mode):
    identifiant, jeton = creer(client, cle_ec)
    autre = "sombre" if mode != "sombre" else "clair"
    client.patch("/api/v1/me", json={"mode_affichage": autre}, headers=auth(jeton))
    r = client.patch("/api/v1/me", json={"mode_affichage": mode}, headers=auth(jeton))
    assert r.status_code == 200
    corps = r.json()
    assert corps["mode_affichage"] == mode
    assert corps["id"] == str(identifiant) and corps["role"] == "etudiant" and corps["actif"] is True
    assert mode_de(base_migree[0], identifiant) == mode
    assert client.get("/api/v1/me", headers=auth(jeton)).json()["mode_affichage"] == mode


@pytest.mark.parametrize(
    "corps",
    [
        {"mode_affichage": "rose"},
        {"mode_affichage": None},
        {"mode_affichage": 1},
        {"mode_affichage": "clair", "role": "administrateur"},
        {"mode_affichage": "clair", "actif": False},
        {"mode_affichage": "clair", "email": "pirate@example.com"},
        {"mode_affichage": "clair", "id": str(uuid.uuid4())},
        {"mode_affichage": "clair", "autre": 1},
        {"role": "administrateur"},
        {"actif": False},
        {"email": "pirate@example.com"},
        {},
    ],
)
def test_patch_invalide_422_sans_ecriture(client, cle_ec, base_migree, corps):
    _, jeton = creer(client, cle_ec)
    avant = lire(base_migree[0], "SELECT * FROM profils")
    r = client.patch("/api/v1/me", json=corps, headers=auth(jeton))
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE"
    assert lire(base_migree[0], "SELECT * FROM profils") == avant


def test_patch_sans_corps_422(client, cle_ec):
    _, jeton = creer(client, cle_ec)
    r = client.patch("/api/v1/me", headers=auth(jeton))
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE"


def test_patch_non_authentifie_401(client):
    r = client.patch("/api/v1/me", json={"mode_affichage": "sombre"})
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
    r = client.patch("/api/v1/me", json={"mode_affichage": "sombre"}, headers={"Authorization": "Bearer x"})
    assert r.status_code == 401


def test_patch_profil_absent_401(client, cle_ec, base_migree):
    jeton = cle_ec.signer(claims())
    r = client.patch("/api/v1/me", json={"mode_affichage": "sombre"}, headers=auth(jeton))
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
    assert lire(base_migree[0], "SELECT count(*) FROM profils")[0][0] == 0


def test_patch_desactive_403_sans_ecriture(client, cle_ec, base_migree):
    identifiant, jeton = creer(client, cle_ec)
    with psycopg.connect(base_migree[0], autocommit=True) as admin:
        admin.execute("UPDATE profils SET actif = false")
    r = client.patch("/api/v1/me", json={"mode_affichage": "sombre"}, headers=auth(jeton))
    assert r.status_code == 403 and r.json()["code"] == "COMPTE_DESACTIVE"
    assert mode_de(base_migree[0], identifiant) == "systeme"


def test_patch_isolation_entre_deux_profils(client, cle_ec, base_migree):
    a, jeton_a = creer(client, cle_ec)
    b, _ = creer(client, cle_ec)
    r = client.patch("/api/v1/me", json={"mode_affichage": "sombre"}, headers=auth(jeton_a))
    assert r.status_code == 200
    assert mode_de(base_migree[0], a) == "sombre"
    assert mode_de(base_migree[0], b) == "systeme"


def test_patch_ne_journalise_ni_email_ni_jeton(client, cle_ec, caplog):
    identifiant, jeton = creer(client, cle_ec)
    with caplog.at_level(logging.DEBUG):
        client.patch("/api/v1/me", json={"mode_affichage": "sombre"}, headers=auth(jeton))
    texte = "\n".join(r.getMessage() + str(r.__dict__) for r in caplog.records)
    assert jeton not in texte and "@example.com" not in texte and str(identifiant) not in texte


# --------------------------------------------------------------------------- OpenAPI


def test_openapi_entree_du_patch(client):
    schema = client.app.openapi()
    operation = schema["paths"]["/api/v1/me"]["patch"]
    ref = operation["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    entree = schema["components"]["schemas"][ref.rsplit("/", 1)[-1]]
    assert list(entree["properties"]) == ["mode_affichage"]
    assert entree.get("additionalProperties") is False
    assert "mode_affichage" in schema["components"]["schemas"]["ProfilReponse"]["properties"]


def test_valeurs_du_check_egales_au_type(base_migree):
    definition = lire(
        base_migree[0],
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'profils_mode_affichage_valide'",
    )[0][0]
    valeurs = set(re.findall(r"'([a-z]+)'::text", definition))
    assert valeurs == set(get_args(ModeAffichage))


def test_service_refuse_desactive_et_absent_sans_ecriture(client, cle_ec, base_migree):
    """`profil_actif` neutralisé : la clause `AND actif` et la branche « aucune ligne » tiennent seules."""
    identifiant, jeton = creer(client, cle_ec)
    client.app.dependency_overrides[profil_actif] = lambda: {}
    try:
        with psycopg.connect(base_migree[0], autocommit=True) as admin:
            admin.execute("UPDATE profils SET actif = false")
        r = client.patch("/api/v1/me", json={"mode_affichage": "sombre"}, headers=auth(jeton))
        assert r.status_code == 403 and r.json()["code"] == "COMPTE_DESACTIVE"
        assert mode_de(base_migree[0], identifiant) == "systeme"

        inconnu = cle_ec.signer(claims())  # aucun profil pour cette identité
        r = client.patch("/api/v1/me", json={"mode_affichage": "sombre"}, headers=auth(inconnu))
        assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
        assert mode_de(base_migree[0], identifiant) == "systeme"
    finally:
        client.app.dependency_overrides.pop(profil_actif, None)
