"""Story 1.5 (backend) : migration 0002, attribution du rôle, GET /api/v1/me, garde d'accès admin."""

import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
import pytest

from app.migrate import DOSSIER_PAR_DEFAUT, appliquer_migrations
from tests.test_profil_auth import (  # noqa: F401  (fixtures réutilisées)
    SUPABASE_URL,
    auth,
    base_migree,
    claims,
    cle_ec,
    cle_rsa,
    client,
    construire,
    lire,
    nb_lignes,
)

ADMIN = "Prof@Exemple.fr"


def jeton_github(cle, email="prof@exemple.fr", verifie=True, fournisseur="github", sub=None, **plus):
    return cle.signer(
        claims(
            sub,
            email=email,
            email_verified=verifie,
            app_metadata={"provider": fournisseur},
            **plus,
        )
    )


@pytest.fixture
def client_admin(construire):
    return construire(ADMIN_EMAIL=ADMIN)[0]


def role_de(dsn, email):
    return lire(dsn, "SELECT role FROM profils WHERE email = %s", (email,))[0][0]


# --------------------------------------------------------------------------- migration


def test_migration_0002_sur_base_peuplee(base_vierge):
    dossier_0001 = Path(DOSSIER_PAR_DEFAUT)
    # Applique 0001 seule dans un dossier temporaire, peuple, puis applique 0002.
    import shutil
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        shutil.copy(dossier_0001 / "0001_profils.sql", tmp)
        appliquer_migrations(base_vierge, Path(tmp))
    with psycopg.connect(base_vierge, autocommit=True) as c:
        for i in range(3):
            c.execute("INSERT INTO profils (id, email) VALUES (%s, %s)", (uuid.uuid4(), f"e{i}@x.fr"))
    assert appliquer_migrations(base_vierge) == [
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
    assert lire(base_vierge, "SELECT DISTINCT role FROM profils") == [("etudiant",)]
    with psycopg.connect(base_vierge, autocommit=True) as c:
        c.execute("UPDATE profils SET role = 'administrateur' WHERE email = 'e0@x.fr'")
        with pytest.raises(psycopg.errors.UniqueViolation):
            c.execute("UPDATE profils SET role = 'administrateur' WHERE email = 'e1@x.fr'")
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute("UPDATE profils SET role = 'root' WHERE email = 'e2@x.fr'")


def test_role_applicatif_lit_et_insere_role_sans_le_modifier(base_migree):
    _, dsn_app = base_migree
    with psycopg.connect(dsn_app, autocommit=True) as c:
        c.execute(
            "INSERT INTO profils (id, email, role) VALUES (%s, 'a@x.fr', 'administrateur')",
            (uuid.uuid4(),),
        )
        assert c.execute("SELECT role FROM profils").fetchone()[0] == "administrateur"
        c.execute("UPDATE profils SET nom = 'Nom'")  # colonnes ordinaires : permis
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE profils SET role = 'etudiant'")


# --------------------------------------------------------------------------- attribution


def test_premier_administrateur(client_admin, cle_ec, base_migree):
    r = client_admin.post("/api/v1/me", headers=auth(jeton_github(cle_ec)))
    assert r.status_code == 201 and r.json()["role"] == "administrateur"
    assert role_de(base_migree[0], "prof@exemple.fr") == "administrateur"


@pytest.mark.parametrize(
    "variante",
    [
        {"verifie": False},
        {"fournisseur": "email"},
        {"fournisseur": "google"},
        {"email": "prof+x@exemple.fr"},
        {"email": "pro.f@exemple.fr"},
    ],
)
def test_non_eligible_devient_etudiant(client_admin, cle_ec, variante):
    r = client_admin.post("/api/v1/me", headers=auth(jeton_github(cle_ec, **variante)))
    assert r.status_code == 201 and r.json()["role"] == "etudiant"


def test_email_verified_absent_du_jeton(client_admin, cle_ec):
    jeton = cle_ec.signer(claims(email="prof@exemple.fr", app_metadata={"provider": "github"}))
    assert client_admin.post("/api/v1/me", headers=auth(jeton)).json()["role"] == "etudiant"


def test_fournisseur_absent_du_jeton(client_admin, cle_ec):
    jeton = cle_ec.signer(claims(email="prof@exemple.fr", email_verified=True))
    assert client_admin.post("/api/v1/me", headers=auth(jeton)).json()["role"] == "etudiant"


def test_email_verified_dans_user_metadata_accepte(client_admin, cle_ec):
    jeton = cle_ec.signer(
        claims(
            email="prof@exemple.fr",
            app_metadata={"provider": "github"},
            user_metadata={"email_verified": True},
        )
    )
    assert client_admin.post("/api/v1/me", headers=auth(jeton)).json()["role"] == "administrateur"


def test_email_verified_chaine_refuse(client_admin, cle_ec):
    jeton = cle_ec.signer(
        claims(email="prof@exemple.fr", email_verified="true", app_metadata={"provider": "github"})
    )
    assert client_admin.post("/api/v1/me", headers=auth(jeton)).json()["role"] == "etudiant"


def test_role_du_jeton_ignore(client_admin, cle_ec, base_migree):
    jeton = cle_ec.signer(
        claims(
            role="administrateur",
            user_metadata={"role": "administrateur"},
            app_metadata={"role": "administrateur", "provider": "github"},
        )
    )
    r = client_admin.post("/api/v1/me", headers=auth(jeton))
    assert r.json()["role"] == "etudiant"
    assert client_admin.get("/api/v1/admin/acces", headers=auth(jeton)).status_code == 403


def test_administrateur_existant_nouveau_profil_etudiant_et_avertissement(
    client_admin, cle_ec, base_migree, caplog
):
    with psycopg.connect(base_migree[0], autocommit=True) as c:
        c.execute("INSERT INTO profils (id, email, role) VALUES (%s, 'autre@x.fr', 'administrateur')", (uuid.uuid4(),))
    caplog.set_level(logging.DEBUG)
    r = client_admin.post("/api/v1/me", headers=auth(jeton_github(cle_ec)))
    assert r.status_code == 201 and r.json()["role"] == "etudiant"
    avertissements = [x for x in caplog.records if x.levelno == logging.WARNING and x.name == "app.auth"]
    assert len(avertissements) == 1
    texte = " ".join(f"{x.getMessage()} {x.__dict__}" for x in caplog.records)
    assert "prof@exemple.fr" not in texte and "autre@x.fr" not in texte
    assert nb_lignes(base_migree[0], "profils") == 2


def test_reconnexion_ne_change_jamais_le_role(construire, cle_ec, base_migree):
    # Un étudiant porte l'adresse de ADMIN_EMAIL alors qu'un administrateur existe.
    client, _ = construire(ADMIN_EMAIL=ADMIN)
    with psycopg.connect(base_migree[0], autocommit=True) as c:
        c.execute("INSERT INTO profils (id, email, role) VALUES (%s, 'autre@x.fr', 'administrateur')", (uuid.uuid4(),))
    identifiant = uuid.uuid4()
    assert client.post("/api/v1/me", headers=auth(jeton_github(cle_ec, sub=identifiant))).json()["role"] == "etudiant"
    with psycopg.connect(base_migree[0], autocommit=True) as c:
        c.execute("DELETE FROM profils WHERE email = 'autre@x.fr'")  # l'administrateur disparaît
    r = client.post("/api/v1/me", headers=auth(jeton_github(cle_ec, sub=identifiant)))
    assert r.status_code == 200 and r.json()["role"] == "etudiant"
    assert lire(base_migree[0], "SELECT count(*) FROM profils WHERE role = 'administrateur'")[0][0] == 0


def test_admin_email_change_aucun_role_ne_change(construire, cle_ec, base_migree):
    client, _ = construire(ADMIN_EMAIL=ADMIN)
    identifiant = uuid.uuid4()
    assert client.post("/api/v1/me", headers=auth(jeton_github(cle_ec, sub=identifiant))).json()["role"] == "administrateur"
    client2, _ = construire(ADMIN_EMAIL="nouveau@exemple.fr")
    r = client2.post("/api/v1/me", headers=auth(jeton_github(cle_ec, sub=identifiant)))
    assert r.status_code == 200 and r.json()["role"] == "administrateur"
    r = client2.post(
        "/api/v1/me", headers=auth(jeton_github(cle_ec, email="nouveau@exemple.fr"))
    )
    assert r.status_code == 201 and r.json()["role"] == "etudiant"  # un administrateur existe déjà
    assert lire(base_migree[0], "SELECT count(*) FROM profils WHERE role = 'administrateur'")[0][0] == 1


def test_creations_simultanees_un_seul_administrateur(client_admin, cle_ec, base_migree):
    def appel(_):
        r = client_admin.post("/api/v1/me", headers=auth(jeton_github(cle_ec, sub=uuid.uuid4())))
        return r.status_code, r.json().get("role")

    with ThreadPoolExecutor(8) as pool:
        resultats = list(pool.map(appel, range(8)))
    assert all(statut == 201 for statut, _ in resultats), resultats
    assert [role for _, role in resultats].count("administrateur") == 1
    assert lire(base_migree[0], "SELECT count(*) FROM profils WHERE role = 'administrateur'")[0][0] == 1


# --------------------------------------------------------------------------- GET /me


def test_get_me(client, cle_ec, base_migree):
    identifiant = uuid.uuid4()
    jeton = cle_ec.signer(claims(identifiant))
    assert client.get("/api/v1/me", headers=auth(jeton)).status_code == 401  # pas encore de profil
    client.post("/api/v1/me", headers=auth(jeton))
    avant = lire(base_migree[0], "SELECT derniere_connexion FROM profils")[0][0]
    r = client.get("/api/v1/me", headers=auth(jeton))
    assert r.status_code == 200
    assert r.json() == {
        "id": str(identifiant),
        "email": "etudiant@example.com",
        "nom": "Étudiante Test",
        "actif": True,
        "role": "etudiant",
        "mode_affichage": "systeme",
        "information_vue": False,
        "longueur_max_question": 2000,
    }
    assert lire(base_migree[0], "SELECT derniere_connexion FROM profils")[0][0] == avant  # sans écriture


def test_get_me_sans_jeton_401(client):
    r = client.get("/api/v1/me")
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"


# --------------------------------------------------------------------------- garde d'accès


def test_garde_admin(client_admin, cle_ec):
    etudiant = cle_ec.signer(claims())
    client_admin.post("/api/v1/me", headers=auth(etudiant))
    r = client_admin.get("/api/v1/admin/acces", headers=auth(etudiant))
    assert r.status_code == 403
    assert r.json()["code"] == "ACCES_REFUSE" and r.json()["request_id"]

    admin = jeton_github(cle_ec)
    client_admin.post("/api/v1/me", headers=auth(admin))
    r = client_admin.get("/api/v1/admin/acces", headers=auth(admin))
    assert r.status_code == 204 and r.content == b""


def test_garde_admin_sans_jeton_ou_invalide_401(client_admin, cle_ec):
    for en_tetes in ({}, auth("pas.un.jeton")):
        r = client_admin.get("/api/v1/admin/acces", headers=en_tetes)
        assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"


def test_garde_admin_sans_profil_401(client_admin, cle_ec):
    # Depuis la story 1.6 : un jeton valide sans profil est une connexion expirée.
    r = client_admin.get("/api/v1/admin/acces", headers=auth(jeton_github(cle_ec)))
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"


# --------------------------------------------------------------------------- OpenAPI


def test_openapi_aucun_role_en_entree(client):
    schema = client.get("/openapi.json").json()
    for chemin, operations in schema["paths"].items():
        for methode, operation in operations.items():
            if (methode, chemin) == ("patch", "/api/v1/me"):
                # Seul corps d'entrée autorisé : `mode_affichage` (rien sur le rôle).
                corps = operation["requestBody"]["content"]["application/json"]["schema"]
                entree = schema["components"]["schemas"][corps["$ref"].rsplit("/", 1)[-1]]
                assert list(entree["properties"]) == ["mode_affichage"]
            elif (methode, chemin) == ("post", "/api/v1/admin/documents"):
                # Import (story 2.1) : formulaire multipart sans aucun champ de rôle.
                corps = operation["requestBody"]["content"]["multipart/form-data"]["schema"]
                assert not [n for n in corps["properties"] if "role" in n.lower()]
            elif (methode, chemin) == ("put", "/api/v1/admin/etudiants/{id}/acces"):
                # Accès d'un compte (story 6.3, adapté à la story 6.4 : ce test n'avait pas été mis à jour) : `actif` seulement.
                corps = operation["requestBody"]["content"]["application/json"]["schema"]
                entree = schema["components"]["schemas"][corps["$ref"].rsplit("/", 1)[-1]]
                assert list(entree["properties"]) == ["actif"] and entree["additionalProperties"] is False
            elif methode == "patch" and chemin.startswith("/api/v1/admin/"):
                # Modification d'un Document ou renommage d'une Matière (story 2.7a) : corps JSON sans rôle.
                corps = operation["requestBody"]["content"]["application/json"]["schema"]
                entree = schema["components"]["schemas"][corps["$ref"].rsplit("/", 1)[-1]]
                assert not [n for n in entree["properties"] if "role" in n.lower()]
                assert entree["additionalProperties"] is False
            elif (methode, chemin) == ("post", "/api/v1/sessions/{session_id}/messages"):
                # Question (story 3.1) : `client_message_id` et `contenu` seulement, aucun champ de rôle.
                corps = operation["requestBody"]["content"]["application/json"]["schema"]
                entree = schema["components"]["schemas"][corps["$ref"].rsplit("/", 1)[-1]]
                assert sorted(entree["properties"]) == ["client_message_id", "contenu", "pii_confirmee"]  # story 5.4
                assert entree["additionalProperties"] is False
            elif (methode, chemin) == ("patch", "/api/v1/sessions/{session_id}"):
                # Renommage (story 4.5) : `titre` seulement, aucun champ de rôle ni de propriétaire.
                corps = operation["requestBody"]["content"]["application/json"]["schema"]
                entree = schema["components"]["schemas"][corps["$ref"].rsplit("/", 1)[-1]]
                assert list(entree["properties"]) == ["titre"]
                assert entree["additionalProperties"] is False
            elif (methode, chemin) == ("put", "/api/v1/sessions/{session_id}/messages/{message_id}/evaluation"):
                # Évaluation (story 3.12) : `evaluation` seulement (positive, negative ou null), aucun champ de rôle.
                corps = operation["requestBody"]["content"]["application/json"]["schema"]
                entree = schema["components"]["schemas"][corps["$ref"].rsplit("/", 1)[-1]]
                assert list(entree["properties"]) == ["evaluation"]
                assert entree["additionalProperties"] is False
            else:
                assert "requestBody" not in operation, (methode, chemin)
            assert not [p for p in operation.get("parameters", []) if "role" in p["name"].lower()]
    routes_admin = [c for c in schema["paths"] if "admin" in c]
    assert sorted(routes_admin) == [
        "/api/v1/admin/acces",
        "/api/v1/admin/documents",
        "/api/v1/admin/documents/{document_id}",
        "/api/v1/admin/documents/{document_id}/indexation",
        "/api/v1/admin/documents/{document_id}/passages-en-quarantaine",
        "/api/v1/admin/documents/{document_id}/passages/{passage_id}",
        "/api/v1/admin/documents/{document_id}/passages/{passage_id}/autoriser",
        "/api/v1/admin/etudiants",  # stories 6.2 et 6.3 (liste, accès) ; liste adaptée à la story 6.4
        "/api/v1/admin/etudiants/{id}/acces",
        "/api/v1/admin/garde-fous",  # story 6.7 (liste omise jusqu'ici : échec antérieur à la story 8.1, corrigé ici)
        "/api/v1/admin/matieres",
        "/api/v1/admin/matieres/{matiere_id}",
        "/api/v1/admin/statistiques",  # story 6.5
        "/api/v1/admin/tableau-de-bord",  # story 6.4
    ]
    assert list(schema["paths"]["/api/v1/admin/acces"]) == ["get"]
    role = schema["components"]["schemas"]["ProfilReponse"]["properties"]["role"]
    assert role["enum"] == ["etudiant", "administrateur"]
    # Routes de Document : import (POST), liste (GET, 2.2a), relance (POST, 2.4a), détail, modification,
    # quarantaine (2.7a), aucun service de fichier.
    assert sorted(c for c in schema["paths"] if "document" in c.lower()) == [
        "/api/v1/admin/documents",
        "/api/v1/admin/documents/{document_id}",
        "/api/v1/admin/documents/{document_id}/indexation",
        "/api/v1/admin/documents/{document_id}/passages-en-quarantaine",
        "/api/v1/admin/documents/{document_id}/passages/{passage_id}",
        "/api/v1/admin/documents/{document_id}/passages/{passage_id}/autoriser",
    ]
    assert list(schema["paths"]["/api/v1/admin/documents/{document_id}/indexation"]) == ["post"]
    assert sorted(schema["paths"]["/api/v1/admin/documents"]) == ["get", "post"]
    assert list(schema["paths"]["/api/v1/admin/matieres"]) == ["get"]
    assert list(schema["paths"]["/api/v1/admin/matieres/{matiere_id}"]) == ["patch"]
