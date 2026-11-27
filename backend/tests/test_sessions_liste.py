"""Story 4.1 (backend) : migration 0017 et `GET /api/v1/sessions` (liste des Sessions de la barre latérale)."""

import asyncio
import base64
import datetime
import json
import uuid

import psycopg
import pytest

from app.core.deps import creer_pool
from app.modules.sessions import service
from app.openapi_export import construire_schema
from tests.test_actions_reponse import echange, evaluer, regenerer  # noqa: F401
from tests.test_profil_auth import auth, base_migree, claims, cle_ec, cle_rsa, construire, lire  # noqa: F401
from tests.test_sessions_lecture import inserer, minute
from tests.test_sessions_questions import (  # noqa: F401  (fixtures et aides réutilisées)
    EMAIL_AUTRE,
    EMAIL_ETUDIANT,
    URL,
    banc,
    creer,
    envoyer,
    fabrique,
    profil_id,
)

T0 = datetime.datetime(2026, 11, 1, 10, 0, tzinfo=datetime.timezone.utc)


def avec_question(banc, instant, titre="Titre", entetes=None):
    """Session de l'Étudiant (ou de `entetes`) avec une question enregistrée et `maj_le = instant`."""
    sid = creer(banc, entetes)
    inserer(banc.dsn, sid, "utilisateur", "Q", "ok", instant)
    fixer(banc.dsn, sid, instant, titre)
    return sid


def fixer(dsn, sid, instant, titre="Titre"):
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute("UPDATE sessions SET maj_le = %s, titre = %s WHERE id = %s", (instant, titre, sid))


def maj_de(dsn, sid):
    return lire(dsn, "SELECT maj_le FROM sessions WHERE id = %s", (sid,))[0][0]


def liste(banc, entetes=None, **params):
    return banc.client.get(URL, params=params, headers=entetes or banc.etudiant)


def ids(reponse):
    return [i["id"] for i in reponse.json()["items"]]


def curseur_brut(valeur) -> str:
    return base64.urlsafe_b64encode(json.dumps(valeur).encode()).decode().rstrip("=")


# --------------------------------------------------------------------------- migration 0017


def test_migration_0017_index_sans_table_ni_colonne(base_migree):
    dsn, _ = base_migree
    assert ("0017",) in lire(dsn, "SELECT version FROM schema_migrations ORDER BY 1")
    definition = lire(dsn, "SELECT indexdef FROM pg_indexes WHERE indexname = 'sessions_proprietaire_maj_id_idx'")
    assert len(definition) == 1 and "(proprietaire_id, maj_le DESC, id DESC)" in definition[0][0]
    colonnes = {c for (c,) in lire(dsn, "SELECT column_name FROM information_schema.columns WHERE table_name = 'sessions'")}
    # Story 4.3 (migration 0018) : trois colonnes du résumé glissant s'ajoutent ; aucune autre.
    assert colonnes == {
        "id", "proprietaire_id", "titre", "cree_le", "maj_le", "resume", "resume_jusqu_au_message_id", "version_resume",
    }


# --------------------------------------------------------------------------- contenu et ordre


def test_sessions_sans_question_exclues_et_reponse_non_ok_incluse(banc):
    creer(banc)  # jamais utilisée
    avec_question(banc, minute(0), "Avec question")
    seule_reponse_erreur = creer(banc)
    inserer(banc.dsn, seule_reponse_erreur, "utilisateur", "Q", "ok", minute(1))
    inserer(banc.dsn, seule_reponse_erreur, "assistant", "", "erreur", minute(2))
    en_cours = creer(banc)
    inserer(banc.dsn, en_cours, "utilisateur", "Q", "ok", minute(3))
    inserer(banc.dsn, en_cours, "assistant", "", "en_generation", minute(4))
    r = liste(banc)
    assert r.status_code == 200, r.text
    assert {i["titre"] for i in r.json()["items"]} == {"Avec question", None}
    assert {seule_reponse_erreur, en_cours} <= set(ids(r)) and len(ids(r)) == 3


def test_champs_et_titre_nul(banc):
    sid = creer(banc)
    inserer(banc.dsn, sid, "utilisateur", "Q", "ok", minute(0))
    r = liste(banc)
    corps = r.json()
    assert list(corps) == ["items", "next_cursor"] and corps["next_cursor"] is None
    assert set(corps["items"][0]) == {"id", "titre", "cree_le", "maj_le"}
    assert corps["items"][0]["id"] == sid and corps["items"][0]["titre"] is None


def test_liste_vide(banc):
    r = liste(banc)
    assert r.status_code == 200 and r.json() == {"items": [], "next_cursor": None}


def test_ordre_maj_le_puis_id_decroissants(banc):
    a = avec_question(banc, minute(1), "a")
    b = avec_question(banc, minute(5), "b")
    egales = [avec_question(banc, minute(3), f"e{i}") for i in range(3)]
    attendu = [b] + sorted(egales, key=uuid.UUID, reverse=True) + [a]
    assert ids(liste(banc)) == attendu


# --------------------------------------------------------------------------- limite et curseur


@pytest.mark.parametrize("limite", ["0", "-1", "101", "abc", "", "1.5"])
def test_limite_hors_bornes_422(banc, limite):
    r = banc.client.get(f"{URL}?limite={limite}", headers=banc.etudiant)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE", r.text


def test_limites_extremes_acceptees_et_defaut_30(banc):
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        pid = profil_id(banc.dsn, EMAIL_ETUDIANT)
        c.execute(
            "INSERT INTO sessions (proprietaire_id, titre, maj_le) "
            "SELECT %s, 't' || g, now() - g * interval '1 minute' FROM generate_series(1, 105) g",
            (pid,),
        )
        c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) "
            "SELECT id, 'utilisateur', 'q', 'ok', gen_random_uuid() FROM sessions"
        )
    r = liste(banc)
    assert len(r.json()["items"]) == 30 and r.json()["next_cursor"] is not None
    assert len(liste(banc, limite=1).json()["items"]) == 1
    assert len(liste(banc, limite=100).json()["items"]) == 100


@pytest.mark.parametrize(
    "curseur",
    [
        "!!!",
        "abc",
        "x" * 300,
        curseur_brut("pas une liste"),
        curseur_brut([1, 2]),
        curseur_brut(["2026-11-01T10:00:00+00:00"]),
        curseur_brut(["pas une date", str(uuid.uuid4())]),
        curseur_brut(["2026-11-01T10:00:00", str(uuid.uuid4())]),  # sans fuseau
        curseur_brut(["2026-11-01T10:00:00+00:00", "pas un uuid"]),
        curseur_brut(["2026-11-01T10:00:00+00:00", None]),
        base64.urlsafe_b64encode(b"\xff\xfe").decode(),
    ],
)
def test_curseur_invalide_422(banc, curseur):
    avec_question(banc, minute(0))
    r = liste(banc, curseur=curseur)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE", r.text


def test_pagination_sans_repetition_ni_omission(banc):
    attendu = [avec_question(banc, minute(i % 3), f"s{i}") for i in range(7)]
    tout, curseur, pages = [], None, 0
    while True:
        params = {"limite": 3, **({"curseur": curseur} if curseur else {})}
        r = liste(banc, **params)
        assert r.status_code == 200, r.text
        tout += ids(r)
        pages += 1
        curseur = r.json()["next_cursor"]
        if curseur is None:
            break
    assert pages == 3 and len(tout) == 7 and set(tout) == set(attendu)
    assert liste(banc, limite=7).json()["next_cursor"] is None  # exactement une page : pas de suite


def test_stabilite_sous_insertion_entre_deux_pages(banc):
    initiales = [avec_question(banc, minute(i), f"s{i}") for i in range(6)]
    p1 = liste(banc, limite=3)
    assert ids(p1) == initiales[::-1][:3]
    # Entre les deux appels : nouvelle session en tête et reprise d'une session déjà vue.
    nouvelle = avec_question(banc, minute(50), "nouvelle")
    fixer(banc.dsn, initiales[5], minute(60), "reprise")
    p2 = liste(banc, limite=3, curseur=p1.json()["next_cursor"])
    assert ids(p2) == initiales[::-1][3:]  # ni répétition, ni omission du reste
    assert nouvelle not in ids(p2) and not set(ids(p1)) & set(ids(p2))
    assert p2.json()["next_cursor"] is None


# --------------------------------------------------------------------------- accès et isolation


def test_administrateur_desactive_et_sans_jeton(banc):
    avec_question(banc, minute(0))
    r = liste(banc, entetes=banc.admin)
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE", r.text
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("UPDATE profils SET actif = false WHERE email = %s", (EMAIL_ETUDIANT,))
    r = liste(banc)
    assert r.status_code == 403 and r.json()["code"] == "COMPTE_DESACTIVE", r.text
    r = banc.client.get(URL)
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"


def test_isolation_entre_deux_etudiants(banc):
    a = [avec_question(banc, minute(i), f"secret-A{i}") for i in range(4)]
    b = [avec_question(banc, minute(i), f"B{i}", entetes=banc.autre) for i in range(2)]
    rb = liste(banc, entetes=banc.autre)
    assert set(ids(rb)) == set(b) and "secret-A" not in rb.text and not set(a) & set(ids(rb))
    curseur_a = liste(banc, limite=2).json()["next_cursor"]
    assert curseur_a is not None
    rb2 = liste(banc, entetes=banc.autre, curseur=curseur_a)
    assert rb2.status_code == 200 and set(ids(rb2)) <= set(b) and "secret-A" not in rb2.text
    curseur_b = liste(banc, entetes=banc.autre, limite=1).json()["next_cursor"]
    assert set(ids(liste(banc, curseur=curseur_b))) <= set(a)  # et inversement


def test_aucune_route_admin_ne_liste_de_sessions():
    chemins = construire_schema()["paths"]
    admin = [p for p in chemins if "/admin" in p]
    assert not [p for p in admin if "session" in p.lower()]
    assert not any("SessionsReponse" in str(chemins[p]) or "SessionResume" in str(chemins[p]) for p in admin)


def test_contrat_openapi_de_la_liste():
    schema = construire_schema()
    operation = schema["paths"]["/api/v1/sessions"]["get"]
    assert {"200", "401", "403", "422", "503"} <= set(operation["responses"])
    assert {p["name"] for p in operation["parameters"]} == {"limite", "curseur", "q"}
    assert set(schema["components"]["schemas"]["SessionsReponse"]["properties"]) == {"items", "next_cursor"}
    assert set(schema["components"]["schemas"]["SessionResume"]["properties"]) == {"id", "titre", "cree_le", "maj_le"}


# --------------------------------------------------------------------------- plan d'exécution


def test_plan_d_execution_utilise_l_index_sans_tri(banc):
    from app.modules.sessions.repository import SQL_LISTE_SESSIONS

    pid = profil_id(banc.dsn, EMAIL_ETUDIANT)
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute(
            "INSERT INTO sessions (proprietaire_id, titre, maj_le) "
            "SELECT %s, 't' || g, now() - g * interval '1 minute' FROM generate_series(1, 1000) g",
            (pid,),
        )
        c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) "
            "SELECT id, 'utilisateur', 'q', 'ok', gen_random_uuid() FROM sessions"
        )
        c.execute("ANALYZE sessions")
        c.execute("ANALYZE messages")
        plan = "\n".join(
            ligne[0]
            for ligne in c.execute(
                "EXPLAIN " + SQL_LISTE_SESSIONS,
                {"proprietaire": pid, "maj": None, "id": None, "limite": 31},
            ).fetchall()
        )
        plan_curseur = "\n".join(
            ligne[0]
            for ligne in c.execute(
                "EXPLAIN " + SQL_LISTE_SESSIONS,
                {"proprietaire": pid, "maj": T0, "id": uuid.uuid4(), "limite": 31},
            ).fetchall()
        )
    for p in (plan, plan_curseur):
        assert "sessions_proprietaire_maj_id_idx" in p, p
        assert "Sort" not in p and "Seq Scan on sessions" not in p, p


# --------------------------------------------------------------------------- maj_le


def test_maj_le_avance_a_la_creation_de_la_paire_de_messages(banc):
    sid = creer(banc)
    fixer(banc.dsn, sid, minute(-60))
    avant = maj_de(banc.dsn, sid)
    assert envoyer(banc, sid).status_code == 200
    assert maj_de(banc.dsn, sid) > avant
    assert ids(liste(banc)) == [sid]


def test_maj_le_avance_a_la_finalisation_du_message_assistant(banc):
    sid = creer(banc)
    q = inserer(banc.dsn, sid, "utilisateur", "Q", "ok", minute(0))
    r = inserer(banc.dsn, sid, "assistant", "", "en_generation", minute(1))
    fixer(banc.dsn, sid, minute(-60))
    avant = maj_de(banc.dsn, sid)

    async def scenario(proprietaire, message):
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            async with pool.connection() as connexion:
                async with connexion.transaction():
                    return await service.finaliser_message(connexion, proprietaire, message, "ok", "Réponse")
        finally:
            await pool.close()

    # Autre propriétaire : rien n'est finalisé, `maj_le` ne bouge pas.
    assert not asyncio.run(scenario(profil_id(banc.dsn, EMAIL_AUTRE), r))  # story 6.1 : `Finalisation`
    assert maj_de(banc.dsn, sid) == avant
    assert asyncio.run(scenario(profil_id(banc.dsn, EMAIL_ETUDIANT), r))
    assert maj_de(banc.dsn, sid) > avant
    # Déjà finalisé : second appel faux, `maj_le` immobile.
    apres = maj_de(banc.dsn, sid)
    assert not asyncio.run(scenario(profil_id(banc.dsn, EMAIL_ETUDIANT), r))
    assert maj_de(banc.dsn, sid) == apres and q


def test_maj_le_immobile_a_l_evaluation_a_la_lecture_et_a_la_liste(banc):
    sid, q, reponse = echange(banc)
    fixer(banc.dsn, sid, minute(-60))
    avant = maj_de(banc.dsn, sid)
    assert evaluer(banc, sid, reponse, "positive").status_code == 200
    assert maj_de(banc.dsn, sid) == avant
    assert evaluer(banc, sid, reponse, None).status_code == 200
    assert maj_de(banc.dsn, sid) == avant
    assert banc.client.get(f"{URL}/{sid}/messages", headers=banc.etudiant).status_code == 200
    assert liste(banc).status_code == 200
    assert maj_de(banc.dsn, sid) == avant
    # Le renommage n'existe pas encore (story 4.5) : il devra ajouter son propre cas ici.


def test_maj_le_avance_a_la_regeneration_existante(banc):
    sid, q, reponse = echange(banc)
    fixer(banc.dsn, sid, minute(-60))
    avant = maj_de(banc.dsn, sid)
    assert regenerer(banc, sid, reponse).status_code == 200
    assert maj_de(banc.dsn, sid) > avant
