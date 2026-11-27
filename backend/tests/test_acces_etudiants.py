"""Story 6.3 (backend) : désactiver et réactiver un compte (PUT /api/v1/admin/etudiants/{id}/acces).

Aucun appel réseau : le port `AuthAdmin` est remplacé par un faux (qui échoue si un bannissement est tenté) ; vraie base Postgres,
requêtes de l'application par le rôle applicatif. `auth.service.changer_statut` est le seul écrivain de `profils.actif`.
"""

import asyncio
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import psycopg
import pytest
from psycopg.rows import dict_row

from app.adapters.supabase_auth_admin import RevocationEchouee, SupabaseAuthAdmin
from app.modules.auth import service as auth_service
from app.openapi_export import construire_schema
from app.ports import auth_admin as port_auth_admin
from tests.fakes.auth_admin_faux import FauxAuthAdmin
from tests.test_profil_auth import auth, base_migree, cle_ec, cle_rsa, construire, lire  # noqa: F401
from tests.test_renvoi_pannes_interruption import Compteur, evenements
from tests.test_roles import ADMIN, jeton_github  # noqa: F401
from tests.test_sessions_questions import EMAIL_AUTRE, EMAIL_ETUDIANT, banc, creer, envoyer, fabrique, profil_id  # noqa: F401

CHAMPS = {"id", "email", "nom", "actif", "derniere_connexion", "nb_questions", "est_administrateur"}


@pytest.fixture
def faux(banc):
    faux = FauxAuthAdmin()
    banc.app.state.auth_admin = faux
    banc.faux = faux
    return faux


def acces(banc, cible, corps, entetes=None):
    return banc.client.put(
        f"/api/v1/admin/etudiants/{cible}/acces", json=corps, headers=entetes if entetes is not None else banc.admin
    )


def actif(dsn, email):
    return lire(dsn, "SELECT actif FROM profils WHERE email = %s", (email,))[0][0]


def etat_global(dsn):
    return {
        "profils": lire(dsn, "SELECT id, email, nom, actif, role, derniere_connexion, cree_le FROM profils ORDER BY id"),
        "agreges": lire(dsn, "SELECT * FROM compteurs_agreges ORDER BY 1, 2, 3, 4"),
        "par_profil": lire(dsn, "SELECT * FROM compteurs_profil ORDER BY 1"),
        "garde_fous": lire(dsn, "SELECT count(*) FROM evenements_garde_fous"),
        "sessions": lire(dsn, "SELECT id, titre FROM sessions ORDER BY id"),
        "messages": lire(dsn, "SELECT id, statut FROM messages ORDER BY id"),
    }


# --------------------------------------------------------------------------- désactivation, réactivation, idempotence


def test_desactiver_puis_reactiver_renvoie_l_item_a_jour_et_est_idempotent(banc, faux):
    cible = str(profil_id(banc.dsn, EMAIL_ETUDIANT))
    r = acces(banc, cible, {"actif": False})
    assert r.status_code == 200
    item = r.json()
    assert set(item) == CHAMPS and item["id"] == cible and item["actif"] is False and item["est_administrateur"] is False
    assert actif(banc.dsn, EMAIL_ETUDIANT) is False
    assert acces(banc, cible, {"actif": False}).json() == item  # déjà désactivé : 200, rien de plus
    assert acces(banc, cible, {"actif": True}).json()["actif"] is True and actif(banc.dsn, EMAIL_ETUDIANT) is True
    assert acces(banc, cible, {"actif": True}).status_code == 200  # déjà actif : idempotent
    assert len(faux.revocations) == 1  # une seule révocation : la désactivation effective


@pytest.mark.parametrize(
    "corps",
    [{}, {"actif": "true"}, {"actif": 1}, {"actif": 0}, {"actif": None}, {"actif": False, "role": "etudiant"}, {"actif": True, "id": "x"}, []],
)
def test_corps_invalide_422_sans_ecriture(banc, faux, corps):
    avant = etat_global(banc.dsn)
    r = acces(banc, str(profil_id(banc.dsn, EMAIL_ETUDIANT)), corps)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE"
    assert etat_global(banc.dsn) == avant and faux.revocations == []


def test_l_identifiant_vient_du_chemin_jamais_du_corps(banc, faux):
    autre = str(profil_id(banc.dsn, EMAIL_AUTRE))
    assert acces(banc, autre, {"actif": False, "id": str(profil_id(banc.dsn, EMAIL_ETUDIANT))}).status_code == 422
    assert actif(banc.dsn, EMAIL_ETUDIANT) is True and actif(banc.dsn, EMAIL_AUTRE) is True


def test_le_corps_de_la_reponse_ne_contient_que_l_item(banc, faux):
    corps = acces(banc, str(profil_id(banc.dsn, EMAIL_ETUDIANT)), {"actif": False}).text
    assert "role" not in corps


# --------------------------------------------------------------------------- administrateur, inconnu, accès


def test_l_administrateur_ne_peut_pas_etre_desactive_et_rien_n_est_ecrit(banc, faux):
    admin = str(profil_id(banc.dsn, "prof@exemple.fr"))
    avant = etat_global(banc.dsn)
    r = acces(banc, admin, {"actif": False})
    assert r.status_code == 409 and r.json()["code"] == "ADMIN_NON_DESACTIVABLE"
    assert etat_global(banc.dsn) == avant and faux.revocations == []
    r = acces(banc, admin, {"actif": True})  # no-op
    assert r.status_code == 200 and r.json()["est_administrateur"] is True and r.json()["actif"] is True
    assert etat_global(banc.dsn) == avant


def test_la_regle_est_dans_auth_service_pas_seulement_dans_la_route(banc):
    async def corps():
        async with await psycopg.AsyncConnection.connect(banc.dsn_app, row_factory=dict_row) as c:
            admin = (await (await c.execute("SELECT id FROM profils WHERE role = 'administrateur'")).fetchone())["id"]
            with pytest.raises(Exception) as exc:
                await auth_service.changer_statut(c, admin, False)
            assert getattr(exc.value, "code", None) == "ADMIN_NON_DESACTIVABLE" and exc.value.statut == 409

    asyncio.run(corps())
    assert actif(banc.dsn, "prof@exemple.fr") is True


def test_compte_introuvable_corps_identique_pour_inconnu_et_mal_forme(banc, faux):
    r1 = acces(banc, str(uuid.uuid4()), {"actif": False})
    r2 = acces(banc, "pas-un-identifiant", {"actif": False})
    r3 = acces(banc, "12345", {"actif": True})
    for r in (r1, r2, r3):
        assert r.status_code == 404 and r.json()["code"] == "COMPTE_INTROUVABLE"
    sans_id = lambda r: {k: v for k, v in r.json().items() if k != "request_id"}  # noqa: E731
    assert sans_id(r1) == sans_id(r2) == sans_id(r3)
    assert faux.revocations == []


def test_un_etudiant_recoit_403_et_sans_jeton_401_sans_ecriture(banc, faux):
    cible = str(profil_id(banc.dsn, EMAIL_AUTRE))
    r = acces(banc, cible, {"actif": False}, entetes=banc.etudiant)
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE"
    r = acces(banc, cible, {"actif": False}, entetes={})
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
    assert actif(banc.dsn, EMAIL_AUTRE) is True and faux.revocations == []


# --------------------------------------------------------------------------- effet immédiat


def test_requete_suivante_refusee_avec_un_jeton_valide_puis_reactivation(banc, faux):
    cible = str(profil_id(banc.dsn, EMAIL_ETUDIANT))
    assert banc.client.get("/api/v1/me", headers=banc.etudiant).status_code == 200
    assert acces(banc, cible, {"actif": False}).status_code == 200
    for requete in (
        lambda: banc.client.get("/api/v1/me", headers=banc.etudiant),
        lambda: banc.client.post("/api/v1/me", headers=banc.etudiant),
        lambda: banc.client.post("/api/v1/sessions", headers=banc.etudiant),
        lambda: banc.client.get("/api/v1/sessions", headers=banc.etudiant),
    ):
        r = requete()
        assert r.status_code == 403 and r.json()["code"] == "COMPTE_DESACTIVE"
    assert acces(banc, cible, {"actif": True}).status_code == 200
    assert banc.client.get("/api/v1/me", headers=banc.etudiant).status_code == 200  # la personne peut de nouveau se connecter
    assert banc.client.post("/api/v1/me", headers=banc.etudiant).status_code == 200


def test_reactivation_laisse_profil_sessions_questions_et_derniere_connexion_intacts(banc, faux):
    sid = creer(banc)
    assert envoyer(banc, sid).status_code == 200
    cible = str(profil_id(banc.dsn, EMAIL_ETUDIANT))
    avant = etat_global(banc.dsn)
    assert acces(banc, cible, {"actif": False}).status_code == 200
    assert acces(banc, cible, {"actif": True}).status_code == 200
    assert etat_global(banc.dsn) == avant  # profils (dernière connexion comprise), compteurs, garde-fous, Sessions, messages
    assert avant["par_profil"] and avant["sessions"]


def test_aucun_compteur_ni_evenement_de_garde_fous_et_isolation_entre_comptes(banc, faux):
    cible = str(profil_id(banc.dsn, EMAIL_ETUDIANT))
    avant = etat_global(banc.dsn)
    acces(banc, cible, {"actif": False})
    apres = etat_global(banc.dsn)
    assert {k: v for k, v in apres.items() if k != "profils"} == {k: v for k, v in avant.items() if k != "profils"}
    differences = [(a, b) for a, b in zip(avant["profils"], apres["profils"]) if a != b]
    assert len(differences) == 1 and differences[0][0][1] == EMAIL_ETUDIANT  # seul ce compte, seule la colonne `actif`
    a, b = differences[0]
    assert [i for i in range(len(a)) if a[i] != b[i]] == [3]
    assert banc.client.get("/api/v1/me", headers=banc.autre).status_code == 200  # B n'est pas touché
    assert banc.client.get("/api/v1/me", headers=banc.admin).status_code == 200


def test_ecriture_de_actif_par_le_seul_auth_service():
    from pathlib import Path

    racine = Path(__file__).resolve().parents[1] / "app"
    for fichier in racine.rglob("*.py"):
        if "modules/auth" in fichier.as_posix() or "/tests/" in fichier.as_posix():
            continue
        texte = fichier.read_text(encoding="utf-8")
        assert "SET actif" not in texte and "SET role" not in texte, fichier


# --------------------------------------------------------------------------- flux en cours


def desactiver_en_direct(banc, profil):
    """Appelle l'écrivain réel (`auth.service.changer_statut`) depuis un autre fil et une autre boucle d'événements."""

    async def corps():
        async with await psycopg.AsyncConnection.connect(banc.dsn_app, row_factory=dict_row, autocommit=False) as c:
            async with c.transaction():
                await auth_service.changer_statut(c, profil, False)

    with ThreadPoolExecutor(1) as pool:
        pool.submit(asyncio.run, corps()).result()


def test_flux_en_cours_arrete_sans_compteur_erreur(fabrique):
    pipeline = Compteur(n=200, delai=0.1)
    banc = fabrique(pipeline, FLUX_VERIFICATION_SECONDES="0.2")
    pipeline.avant = lambda demande: desactiver_en_direct(banc, demande.proprietaire_id)
    sid = creer(banc)
    r = envoyer(banc, sid)
    assert r.status_code == 200
    evts = evenements(r)
    assert evts[-1] == ("erreur", {"type": "panne", "code": "COMPTE_DESACTIVE"})
    assert pipeline.arrete and pipeline.emis < 20
    assert lire(banc.dsn, "SELECT statut FROM messages WHERE role = 'assistant'") == [("en_generation",)]  # rien d'écrit
    assert [t for (t,) in lire(banc.dsn, "SELECT type FROM compteurs_agreges")].count("erreur") == 0
    assert actif(banc.dsn, EMAIL_ETUDIANT) is False


# --------------------------------------------------------------------------- révocation des sessions Supabase


def test_revocation_en_echec_conserve_la_desactivation_et_journalise_sans_email(banc, caplog):
    banc.app.state.auth_admin = FauxAuthAdmin(echec=RuntimeError(f"boom {EMAIL_ETUDIANT}"))
    cible = str(profil_id(banc.dsn, EMAIL_ETUDIANT))
    with caplog.at_level(logging.DEBUG):
        r = acces(banc, cible, {"actif": False})
    assert r.status_code == 200 and r.json()["actif"] is False
    assert actif(banc.dsn, EMAIL_ETUDIANT) is False
    assert banc.client.get("/api/v1/me", headers=banc.etudiant).json()["code"] == "COMPTE_DESACTIVE"
    assert any("Révocation des sessions Supabase en échec : RuntimeError" in r.getMessage() for r in caplog.records)
    tout = "\n".join(r.getMessage() + repr(r.__dict__) for r in caplog.records if r.name.startswith("app"))
    assert EMAIL_ETUDIANT not in tout and cible not in tout


def test_aucun_bannissement_cote_supabase(banc, faux):
    cible = str(profil_id(banc.dsn, EMAIL_ETUDIANT))
    acces(banc, cible, {"actif": False})
    acces(banc, cible, {"actif": True})
    acces(banc, cible, {"actif": False})
    assert [str(i) for i in faux.revocations] == [cible, cible]  # seule opération appelée ; `ban` aurait levé AssertionError
    assert not any("ban" in nom.lower() for nom in dir(port_auth_admin.AuthAdmin) if not nom.startswith("_"))
    assert not any("ban" in nom.lower() for nom in dir(SupabaseAuthAdmin) if not nom.startswith("_"))


def test_adaptateur_supabase_revoque_par_la_cle_de_service_et_signale_l_echec():
    vues = []

    def gerer(requete: httpx.Request) -> httpx.Response:
        vues.append(requete)
        return httpx.Response(204)

    async def corps():
        cible = uuid.uuid4()
        bon = SupabaseAuthAdmin("http://supabase.test", "cle-service", transport=httpx.MockTransport(gerer))
        ko = SupabaseAuthAdmin("http://supabase.test", "cle-service", transport=httpx.MockTransport(lambda r: httpx.Response(404)))
        try:
            await bon.revoquer_sessions(cible)
            assert [(r.method, r.url.path) for r in vues] == [("DELETE", f"/auth/v1/admin/users/{cible}/sessions")]
            assert vues[0].headers["authorization"] == "Bearer cle-service"
            with pytest.raises(RevocationEchouee) as exc:
                await ko.revoquer_sessions(cible)
            assert "404" in str(exc.value) and str(cible) not in str(exc.value) and "cle-service" not in str(exc.value)
        finally:
            await bon.fermer()
            await ko.fermer()

    asyncio.run(corps())


# --------------------------------------------------------------------------- OpenAPI


def test_schema_openapi_de_la_route_d_acces():
    schema = construire_schema()
    operation = schema["paths"]["/api/v1/admin/etudiants/{id}/acces"]["put"]
    corps = schema["components"]["schemas"]["AccesEntree"]
    assert corps["required"] == ["actif"] and set(corps["properties"]) == {"actif"} and corps["additionalProperties"] is False
    assert {"200", "401", "403", "404", "409", "422"} <= set(operation["responses"])
    assert operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"].endswith("/CompteReponse")
