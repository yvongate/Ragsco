"""Story 3.4 (backend) : `GET /api/v1/sessions/{session_id}/messages` (conversation d'une Session)."""

import asyncio
import datetime
import uuid

import psycopg
from psycopg.rows import dict_row

from app.modules.sessions import repository
from tests.test_profil_auth import auth, base_migree, claims, cle_ec, cle_rsa, construire, lire  # noqa: F401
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


def minute(n):
    return T0 + datetime.timedelta(minutes=n)


def inserer(dsn, session_id, role, contenu, statut, cree_le):
    """Insertion directe (superutilisateur) pour maîtriser dates et statuts."""
    with psycopg.connect(dsn, autocommit=True) as c:
        if role == "utilisateur":
            return c.execute(
                "INSERT INTO messages (session_id, role, contenu, statut, client_message_id, cree_le) "
                "VALUES (%s, 'utilisateur', %s, %s, %s, %s) RETURNING id",
                (session_id, contenu, statut, uuid.uuid4(), cree_le),
            ).fetchone()[0]
        question = c.execute(
            "SELECT id FROM messages WHERE session_id = %s AND role = 'utilisateur' ORDER BY cree_le DESC LIMIT 1",
            (session_id,),
        ).fetchone()[0]
        return c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, message_utilisateur_id, cree_le) "
            "VALUES (%s, 'assistant', %s, %s, %s, %s) RETURNING id",
            (session_id, contenu, statut, question, cree_le),
        ).fetchone()[0]


def lire_messages(banc, session_id, entetes=None):
    return banc.client.get(f"{URL}/{session_id}/messages", headers=entetes or banc.etudiant)


def test_ordre_chronologique_et_champs(banc):
    sid = creer(banc)
    inserer(banc.dsn, sid, "utilisateur", "Q1", "ok", minute(0))
    inserer(banc.dsn, sid, "assistant", "R1", "erreur", minute(1))
    inserer(banc.dsn, sid, "utilisateur", "Q2", "ok", minute(2))
    inserer(banc.dsn, sid, "assistant", "R2 partielle", "interrompue", minute(3))
    r = lire_messages(banc, sid)
    assert r.status_code == 200, r.text
    corps = r.json()
    assert list(corps) == ["items", "next_cursor"] and corps["next_cursor"] is None  # 4.2 : `next_cursor` ajouté
    assert [m["contenu"] for m in corps["items"]] == ["Q1", "R1", "Q2", "R2 partielle"]
    assert [m["role"] for m in corps["items"]] == ["utilisateur", "assistant", "utilisateur", "assistant"]
    assert [m["statut"] for m in corps["items"]] == ["ok", "erreur", "ok", "interrompue"]
    assert all(set(m) == {"id", "role", "contenu", "statut", "cree_le", "decision", "issue", "web_non_consulte", "sources", "evaluation", "masquee", "remplace_message_id", "motif_retrait", "sujet_sensible"} for m in corps["items"])


def test_ordre_independant_de_l_insertion(banc):
    sid = creer(banc)
    inserer(banc.dsn, sid, "utilisateur", "Q2", "ok", minute(5))
    inserer(banc.dsn, sid, "utilisateur", "Q1", "ok", minute(0))
    assert [m["contenu"] for m in lire_messages(banc, sid).json()["items"]] == ["Q1", "Q2"]


def test_question_avant_sa_reponse_a_date_egale(banc):
    sid = creer(banc)
    inserer(banc.dsn, sid, "utilisateur", "Q", "ok", minute(0))
    inserer(banc.dsn, sid, "assistant", "R", "ok", minute(0))
    assert [m["role"] for m in lire_messages(banc, sid).json()["items"]] == ["utilisateur", "assistant"]


def test_session_vide_liste_vide(banc):
    assert lire_messages(banc, creer(banc)).json() == {"items": [], "next_cursor": None}


def test_message_en_generation_exclu(banc):
    sid = creer(banc)
    inserer(banc.dsn, sid, "utilisateur", "Q1", "ok", minute(0))
    inserer(banc.dsn, sid, "assistant", "R1", "ok", minute(1))
    inserer(banc.dsn, sid, "utilisateur", "Q2", "ok", minute(2))
    # Récente : story 3.13, une réponse `en_generation` de plus de 5 minutes est reclassée `erreur` à la lecture.
    inserer(banc.dsn, sid, "assistant", "", "en_generation", datetime.datetime.now(datetime.timezone.utc))
    items = lire_messages(banc, sid).json()["items"]
    assert [m["contenu"] for m in items] == ["Q1", "R1", "Q2"]
    assert "en_generation" not in {m["statut"] for m in items}


def test_message_en_generation_jamais_interroge(banc):
    """Le filtre est dans la requête SQL : la base ne renvoie jamais la ligne `en_generation`."""
    sid = uuid.UUID(creer(banc))
    inserer(banc.dsn, sid, "utilisateur", "Q", "ok", minute(0))
    inserer(banc.dsn, sid, "assistant", "", "en_generation", minute(1))
    proprietaire = profil_id(banc.dsn, EMAIL_ETUDIANT)

    async def scenario():
        vus = []
        async with await psycopg.AsyncConnection.connect(banc.dsn_app, row_factory=dict_row, autocommit=True) as c:
            execute = c.execute

            class Espion:
                def __init__(self, curseur):
                    self._curseur = curseur

                async def fetchall(self):
                    lignes = await self._curseur.fetchall()
                    vus.extend(lignes)
                    return lignes

                def __getattr__(self, nom):
                    return getattr(self._curseur, nom)

            async def espion(requete, params=None, **kw):
                return Espion(await execute(requete, params, **kw))

            c.execute = espion
            return await repository.lister_messages(c, sid, proprietaire), vus

    resultat, vus = asyncio.run(scenario())
    assert [m["contenu"] for m in resultat] == ["Q"]
    lignes_message = [v for v in vus if v["id"] is not None]
    assert len(lignes_message) == 1 and lignes_message[0]["statut"] == "ok"


def test_session_d_autrui_inconnue_ou_mal_formee_404_identique(banc):
    sid = creer(banc)
    inserer(banc.dsn, sid, "utilisateur", "secret", "ok", minute(0))
    vus = []
    for identifiant in (sid, uuid.uuid4(), "pas-un-uuid", "123"):
        r = lire_messages(banc, identifiant, banc.autre)
        assert r.status_code == 404 and r.json()["code"] == "SESSION_INTROUVABLE", r.text
        vus.append({k: v for k, v in r.json().items() if k != "request_id"})
        assert "secret" not in r.text
    assert all(v == vus[0] for v in vus)
    assert lire_messages(banc, sid).status_code == 200


def test_isolation_entre_sessions_et_proprietaires(banc):
    a, b = creer(banc), creer(banc, banc.autre)
    inserer(banc.dsn, a, "utilisateur", "question A", "ok", minute(0))
    inserer(banc.dsn, b, "utilisateur", "question B", "ok", minute(0))
    assert [m["contenu"] for m in lire_messages(banc, a).json()["items"]] == ["question A"]
    assert [m["contenu"] for m in lire_messages(banc, b, banc.autre).json()["items"]] == ["question B"]


def test_etudiant_seulement(banc):
    sid = creer(banc)
    r = lire_messages(banc, sid, banc.admin)
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE"
    assert banc.client.get(f"{URL}/{sid}/messages").status_code == 401


def test_conversation_produite_par_le_flux_relue(banc):
    sid = creer(banc)
    assert envoyer(banc, sid, "Ma question").status_code == 200
    items = lire_messages(banc, sid).json()["items"]
    assert [m["role"] for m in items] == ["utilisateur", "assistant"]
    assert items[0]["contenu"] == "Ma question" and items[1]["statut"] == "ok"


def test_contrat_openapi(banc):
    chemin = banc.client.get("/openapi.json").json()["paths"]["/api/v1/sessions/{session_id}/messages"]["get"]
    assert {"200", "401", "403", "404", "503"} <= set(chemin["responses"])


def test_reponse_retiree_sans_son_texte(banc):
    sid = creer(banc)
    inserer(banc.dsn, sid, "utilisateur", "Q", "ok", minute(0))
    inserer(banc.dsn, sid, "assistant", "", "retiree", minute(1))
    r = lire_messages(banc, sid)
    assert "confidentiel" not in r.text
    items = r.json()["items"]
    assert [(m["statut"], m["contenu"]) for m in items] == [("ok", "Q"), ("retiree", "")]
