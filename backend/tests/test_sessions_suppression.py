"""Stories 4.7 et 4.8 (backend) : `DELETE /api/v1/sessions/{id}` et `DELETE /api/v1/me/sessions`, migration 0020."""

import asyncio
import logging
import uuid

import psycopg
import pytest

from app.core.deps import creer_pool
from app.modules.sessions import repository, service
from app.openapi_export import construire_schema
from tests.test_recherche_generation import fabrique_reelle  # noqa: F401
from tests.test_sessions_liste import avec_question, minute  # noqa: F401
from tests.test_sessions_questions import (  # noqa: F401  (fixtures et aides réutilisées)
    EMAIL_AUTRE,
    EMAIL_ETUDIANT,
    URL,
    banc,
    creer,
    envoyer,
    fabrique,
    nb,
    profil_id,
)
from tests.test_profil_auth import auth, base_migree, claims, cle_ec, cle_rsa, construire, lire  # noqa: F401

HISTORIQUE = "/api/v1/me/sessions"
CANARI = "canari-suppression-4-7"


def sans_request_id(reponse):
    return {k: v for k, v in reponse.json().items() if k != "request_id"}


def peupler(dsn, sid, canari=CANARI):
    """Session portant des messages de TOUS les statuts (dont une réponse masquée), des Sources et un résumé."""
    with psycopg.connect(dsn, autocommit=True) as c:
        question = c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) "
            "VALUES (%s, 'utilisateur', %s, 'ok', %s) RETURNING id",
            (sid, f"Question {canari}", uuid.uuid4()),
        ).fetchone()[0]
        derniere = None
        for statut in ("ok", "retiree", "interrompue", "erreur", "en_generation"):
            derniere = c.execute(
                "INSERT INTO messages (session_id, role, contenu, statut, message_utilisateur_id, decision, issue) "
                "VALUES (%s, 'assistant', %s, %s, %s, %s, %s) RETURNING id",
                (sid, "" if statut == "retiree" else f"Réponse {statut} {canari}", statut, question, *(("mixte", "ok") if statut == "ok" else (None, None))),
            ).fetchone()[0]
            if statut == "ok":
                ok = derniere
                c.execute(
                    "INSERT INTO sources_citees (message_id, ordre, type, nom_document, page_ou_section) "
                    "VALUES (%s, 1, 'cours', 'Doc', 'p. 3'), (%s, 2, 'visuel', 'Doc', 'p. 4')",
                    (ok, ok),
                )
        masque = c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, message_utilisateur_id, masquee, decision, issue) "
            "VALUES (%s, 'assistant', %s, 'ok', %s, true, 'mixte', 'ok') RETURNING id",
            (sid, f"Réponse masquée {canari}", question),
        ).fetchone()[0]
        c.execute(
            "INSERT INTO sources_citees (message_id, ordre, type, nom_document, page_ou_section) VALUES (%s, 1, 'cours', 'Doc', 'p. 9')",
            (masque,),
        )
        c.execute(
            "UPDATE sessions SET resume = %s, resume_jusqu_au_message_id = %s, version_resume = 1 WHERE id = %s",
            (f"Résumé {canari}", ok, sid),
        )
    return {"question": question, "ok": ok}


def source_de(dsn, sid):
    return lire(
        dsn, "SELECT s.id FROM sources_citees s JOIN messages m ON m.id = s.message_id WHERE m.session_id = %s ORDER BY s.ordre, s.id", (sid,)
    )[0][0]


def etat_de(dsn, sid):
    """Tout ce que porte une Session : ligne, messages, sources."""
    return (
        lire(dsn, "SELECT id, proprietaire_id, titre, cree_le, maj_le, resume, version_resume FROM sessions WHERE id = %s", (sid,)),
        lire(dsn, "SELECT id, role, contenu, statut, masquee, evaluation FROM messages WHERE session_id = %s ORDER BY rang", (sid,)),
        lire(
            dsn,
            "SELECT s.id, s.message_id, s.ordre, s.nom_document FROM sources_citees s JOIN messages m ON m.id = s.message_id "
            "WHERE m.session_id = %s ORDER BY s.id",
            (sid,),
        ),
    )


def comptes(dsn):
    return tuple(nb(dsn, t) for t in ("sessions", "messages", "sources_citees"))


def autres_tables(dsn):
    """Empreinte de chaque table hors `sessions`, `messages`, `sources_citees` (aucune autre table n'est touchée)."""
    tables = [
        r[0]
        for r in lire(
            dsn,
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
            "AND tablename NOT IN ('sessions', 'messages', 'sources_citees', 'schema_migrations') ORDER BY 1",
        )
    ]
    return {t: lire(dsn, f"SELECT count(*), md5(string_agg(x::text, ',' ORDER BY x::text)) FROM {t} x")[0] for t in tables}


def supprimer(banc, sid, entetes=None):
    return banc.client.delete(f"{URL}/{sid}", headers=entetes or banc.etudiant)


# --------------------------------------------------------------------------- migration 0020


def test_migration_0020_droit_delete_sur_sessions_seulement(base_migree):
    dsn, _ = base_migree
    assert ("0020",) in lire(dsn, "SELECT version FROM schema_migrations ORDER BY 1")
    droits = {
        t: lire(dsn, f"SELECT has_table_privilege('ragsco_app', '{t}', 'DELETE')")[0][0]
        for t in ("sessions", "messages", "sources_citees")
    }
    assert droits == {"sessions": True, "messages": False, "sources_citees": False}  # les cascades n'ont besoin d'aucun droit
    for role in ("anon", "authenticated"):
        if lire(dsn, "SELECT count(*) FROM pg_roles WHERE rolname = %s", (role,))[0][0]:
            for t in ("sessions", "messages", "sources_citees"):
                assert not lire(dsn, f"SELECT has_table_privilege('{role}', '{t}', 'DELETE')")[0][0]


# --------------------------------------------------------------------------- story 4.7


def test_suppression_purge_tout_et_laisse_les_voisines_intactes(banc):
    cible = avec_question(banc, minute(1), "Cible")
    voisine = avec_question(banc, minute(2), "Voisine")
    de_b = avec_question(banc, minute(3), "De B", entetes=banc.autre)
    peupler(banc.dsn, cible)
    peupler(banc.dsn, voisine, "voisine")
    peupler(banc.dsn, de_b, "b")
    avant_voisine, avant_b = etat_de(banc.dsn, voisine), etat_de(banc.dsn, de_b)
    assert len(etat_de(banc.dsn, cible)[1]) == 8 and len(etat_de(banc.dsn, cible)[2]) == 3
    messages_avant, sources_avant = nb(banc.dsn, "messages"), nb(banc.dsn, "sources_citees")
    autres = autres_tables(banc.dsn)

    r = supprimer(banc, cible)
    assert r.status_code == 204 and r.content == b""
    assert lire(banc.dsn, "SELECT count(*) FROM sessions WHERE id = %s", (cible,))[0][0] == 0
    assert nb(banc.dsn, "messages") == messages_avant - 8 and nb(banc.dsn, "sources_citees") == sources_avant - 3
    assert lire(banc.dsn, "SELECT count(*) FROM messages WHERE session_id = %s", (cible,))[0][0] == 0
    assert etat_de(banc.dsn, voisine) == avant_voisine and etat_de(banc.dsn, de_b) == avant_b
    assert autres_tables(banc.dsn) == autres  # ni compteur, ni document, ni profil


def test_session_vide_et_session_sans_resume_se_suppriment(banc):
    vide = creer(banc)
    assert supprimer(banc, vide).status_code == 204
    assert nb(banc.dsn, "sessions") == 0


def test_second_delete_donne_404_et_corps_identique_a_une_session_inconnue(banc):
    sid = avec_question(banc, minute(1))
    assert supprimer(banc, sid).status_code == 204
    deuxieme = supprimer(banc, sid)
    assert deuxieme.status_code == 404 and deuxieme.json()["code"] == "SESSION_INTROUVABLE"
    reference = supprimer(banc, str(uuid.uuid4()))
    assert sans_request_id(deuxieme) == sans_request_id(reference)
    assert dict(deuxieme.headers).keys() == dict(reference.headers).keys()


@pytest.mark.parametrize("identifiant", ["inconnu", "123", "00000000-0000-0000-0000-000000000000", "x" * 200, "%20"])
def test_404_pour_identifiant_inconnu_ou_mal_forme(banc, identifiant):
    r = banc.client.delete(f"{URL}/{identifiant}", headers=banc.etudiant)
    assert r.status_code == 404 and r.json()["code"] == "SESSION_INTROUVABLE"
    assert sans_request_id(r) == sans_request_id(supprimer(banc, str(uuid.uuid4())))


def test_idor_a_ne_supprime_pas_la_session_de_b(banc):
    sid_b = avec_question(banc, minute(3), "Secret de B", entetes=banc.autre)
    peupler(banc.dsn, sid_b, "secret-b")
    avant = etat_de(banc.dsn, sid_b)
    r = supprimer(banc, sid_b)
    assert r.status_code == 404 and r.json()["code"] == "SESSION_INTROUVABLE" and "secret" not in r.text.lower()
    assert sans_request_id(r) == sans_request_id(supprimer(banc, str(uuid.uuid4())))
    assert etat_de(banc.dsn, sid_b) == avant
    assert supprimer(banc, sid_b, entetes=banc.autre).status_code == 204  # B peut supprimer la sienne


def test_administrateur_desactive_et_sans_jeton(banc):
    sid = avec_question(banc, minute(1))
    r = supprimer(banc, sid, entetes=banc.admin)
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE"
    r = banc.client.delete(f"{URL}/{sid}")
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("UPDATE profils SET actif = false WHERE email = %s", (EMAIL_ETUDIANT,))
    r = supprimer(banc, sid)
    assert r.status_code == 403 and r.json()["code"] == "COMPTE_DESACTIVE"
    assert nb(banc.dsn, "sessions") == 1


def test_apres_suppression_plus_aucune_route_n_atteint_la_session(banc):
    sid = avec_question(banc, minute(1))
    ids = peupler(banc.dsn, sid)
    source = source_de(banc.dsn, sid)
    assert supprimer(banc, sid).status_code == 204
    lecture = banc.client.get(f"{URL}/{sid}/messages", headers=banc.etudiant)
    assert lecture.status_code == 404 and lecture.json()["code"] == "SESSION_INTROUVABLE"
    image = banc.client.get(f"{URL}/{sid}/sources/{source}/image", headers=banc.etudiant)
    assert image.status_code == 404 and image.json()["code"] == "IMAGE_INTROUVABLE"
    envoi = envoyer(banc, sid, "Encore une question")
    assert envoi.status_code == 404 and envoi.json()["code"] == "SESSION_INTROUVABLE"
    assert envoi.headers["content-type"].startswith("application/json")
    regen = banc.client.post(f"{URL}/{sid}/messages/{ids['ok']}/regenerate", headers=banc.etudiant)
    assert regen.status_code == 404 and regen.json()["code"] == "SESSION_INTROUVABLE"
    evalu = banc.client.put(
        f"{URL}/{sid}/messages/{ids['ok']}/evaluation", json={"evaluation": "positive"}, headers=banc.etudiant
    )
    assert evalu.status_code == 404 and evalu.json()["code"] == "SESSION_INTROUVABLE"
    assert banc.client.patch(f"{URL}/{sid}", json={"titre": "T"}, headers=banc.etudiant).status_code == 404
    assert comptes(banc.dsn) == (0, 0, 0)


def test_suppression_ne_journalise_ni_titre_ni_contenu(banc, caplog):
    sid = avec_question(banc, minute(1), "Titre secret 4-7")
    peupler(banc.dsn, sid)
    with caplog.at_level(logging.DEBUG):
        supprimer(banc, sid)
        supprimer(banc, sid)
    texte = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("app"))
    assert CANARI not in texte and "Titre secret" not in texte and sid not in texte


def test_resume_tardif_zero_ligne_apres_suppression(banc):
    sid = avec_question(banc, minute(1))
    ids = peupler(banc.dsn, sid)
    proprietaire = profil_id(banc.dsn, EMAIL_ETUDIANT)
    assert supprimer(banc, sid).status_code == 204

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            async with pool.connection() as c:
                async with c.transaction():
                    assert not await repository.ecrire_resume(
                        c, uuid.UUID(sid), proprietaire, "Résumé tardif", ids["ok"], 1, [ids["ok"]]
                    )
                    assert await repository.lire_pour_resume(c, uuid.UUID(sid), proprietaire, 6, 10) is None
                    assert not await repository.invalider_resume(c, uuid.UUID(sid), proprietaire)
        finally:
            await pool.close()

    asyncio.run(scenario())
    assert comptes(banc.dsn) == (0, 0, 0)  # rien ressuscité


def test_suppression_pendant_un_flux_rien_n_est_ecrit(fabrique_reelle):  # noqa: F811
    """La Session disparaît (avec le rôle applicatif, comme la route) au milieu de la génération : `SESSION_SUPPRIMEE`, tables
    vides, jamais de `fin`."""
    from tests.test_recherche_generation import evenements_http  # noqa: PLC0415

    banc = fabrique_reelle()
    sid = creer(banc)

    def supprimer_pendant_le_flux():
        with psycopg.connect(banc.dsn_app, autocommit=True) as c:
            assert c.execute("DELETE FROM sessions WHERE id = %s", (sid,)).rowcount == 1

    banc.llm.avant_flux = supprimer_pendant_le_flux
    evenements = evenements_http(envoyer(banc, sid, "Question " + CANARI))
    assert "fin" not in [n for n, _ in evenements]
    assert evenements[-1] == ("erreur", {"type": "panne", "code": "SESSION_SUPPRIMEE"})
    assert comptes(banc.dsn) == (0, 0, 0)


def test_contrat_openapi_de_la_suppression_d_une_session():
    schema = construire_schema()
    operation = schema["paths"]["/api/v1/sessions/{session_id}"]["delete"]
    assert {"204", "401", "403", "404", "503"} <= set(operation["responses"])
    assert "content" not in operation["responses"]["204"]


# --------------------------------------------------------------------------- story 4.8


def historique(banc, entetes=None, **kw):
    return banc.client.request("DELETE", HISTORIQUE, headers=entetes or banc.etudiant, **kw)


def test_historique_supprime_tout_y_compris_les_sessions_vides_sans_toucher_b(banc):
    a1 = avec_question(banc, minute(1), "A1")
    a2 = avec_question(banc, minute(2), "A2")
    creer(banc)  # session vide de A
    b1 = avec_question(banc, minute(3), "B1", entetes=banc.autre)
    creer(banc, banc.autre)  # session vide de B
    for sid, c in ((a1, "a1"), (a2, "a2"), (b1, "b1")):
        peupler(banc.dsn, sid, c)
    avant_b = [etat_de(banc.dsn, s) for (s,) in lire(banc.dsn, "SELECT id FROM sessions WHERE proprietaire_id = %s ORDER BY id", (profil_id(banc.dsn, EMAIL_AUTRE),))]
    comptes_b = tuple(
        lire(banc.dsn, q, (profil_id(banc.dsn, EMAIL_AUTRE),))[0][0]
        for q in (
            "SELECT count(*) FROM sessions WHERE proprietaire_id = %s",
            "SELECT count(*) FROM messages m JOIN sessions s ON s.id = m.session_id WHERE s.proprietaire_id = %s",
            "SELECT count(*) FROM sources_citees c JOIN messages m ON m.id = c.message_id JOIN sessions s ON s.id = m.session_id WHERE s.proprietaire_id = %s",
        )
    )
    autres = autres_tables(banc.dsn)
    r = historique(banc)
    assert r.status_code == 200 and r.json() == {"supprimees": 3}
    mien = profil_id(banc.dsn, EMAIL_ETUDIANT)
    assert lire(banc.dsn, "SELECT count(*) FROM sessions WHERE proprietaire_id = %s", (mien,))[0][0] == 0
    assert comptes(banc.dsn) == (comptes_b[0], comptes_b[1], comptes_b[2])  # plus rien que B
    apres_b = [etat_de(banc.dsn, s) for (s,) in lire(banc.dsn, "SELECT id FROM sessions WHERE proprietaire_id = %s ORDER BY id", (profil_id(banc.dsn, EMAIL_AUTRE),))]
    assert apres_b == avant_b
    assert autres_tables(banc.dsn) == autres


def test_historique_vide_repond_0(banc):
    r = historique(banc)
    assert r.status_code == 200 and r.json() == {"supprimees": 0}


@pytest.mark.parametrize(
    "kw",
    [
        {"params": {"q": "x"}},
        {"params": {"proprietaire_id": str(uuid.uuid4())}},
        {"params": {"avant": "2020-01-01"}},
        {"params": {"": ""}},
        {"json": {"ids": []}},
        {"json": {}},
        {"content": b"x"},
    ],
)
def test_parametre_ou_corps_donne_422_sans_ecriture(banc, kw):
    avec_question(banc, minute(1))
    avec_question(banc, minute(2), entetes=banc.autre)
    r = historique(banc, **kw)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE"
    assert nb(banc.dsn, "sessions") == 2


def test_historique_administrateur_desactive_sans_jeton(banc):
    avec_question(banc, minute(1))
    r = historique(banc, entetes=banc.admin)
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE"
    r = banc.client.delete(HISTORIQUE)
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("UPDATE profils SET actif = false WHERE email = %s", (EMAIL_ETUDIANT,))
    r = historique(banc)
    assert r.status_code == 403 and r.json()["code"] == "COMPTE_DESACTIVE"
    assert nb(banc.dsn, "sessions") == 1


def test_tout_ou_rien_avec_erreur_injectee(banc, monkeypatch):
    for i in range(3):
        peupler(banc.dsn, avec_question(banc, minute(i + 1), f"S{i}"), f"s{i}")
    avant = comptes(banc.dsn)
    reel = repository.supprimer_sessions_du_proprietaire

    async def echoue_apres_suppression(connexion, proprietaire_id):
        await reel(connexion, proprietaire_id)  # la suppression a eu lieu dans la transaction…
        raise RuntimeError("panne injectée")  # …puis la transaction est annulée

    monkeypatch.setattr(repository, "supprimer_sessions_du_proprietaire", echoue_apres_suppression)
    r = historique(banc)
    assert r.status_code == 500
    assert comptes(banc.dsn) == avant


def test_service_avec_unite_de_travail_externe_meme_resultat_et_annulation(banc):
    """`supprimer_toutes_les_sessions` : même résultat que la route avec une transaction externe ; l'annulation de la
    transaction externe annule la suppression ; sans transaction fournie, elle ouvre la sienne."""
    mien = profil_id(banc.dsn, EMAIL_ETUDIANT)
    for i in range(2):
        peupler(banc.dsn, avec_question(banc, minute(i + 1), f"S{i}"), f"s{i}")
    creer(banc)
    avant = comptes(banc.dsn)

    class Annulation(Exception):
        pass

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            with pytest.raises(Annulation):
                async with pool.connection() as c:
                    async with c.transaction():
                        assert await service.supprimer_toutes_les_sessions(mien, c) == 3
                        raise Annulation
            assert comptes(banc.dsn) == avant  # annulée avec la transaction de l'appelant
            async with pool.connection() as c:
                async with c.transaction():
                    assert await service.supprimer_toutes_les_sessions(mien, c) == 3
            assert comptes(banc.dsn) == (0, 0, 0)
            assert await service.supprimer_toutes_les_sessions(mien, pool=pool) == 0  # transaction propre
            with pytest.raises(ValueError):
                await service.supprimer_toutes_les_sessions(mien)
        finally:
            await pool.close()

    asyncio.run(scenario())


def test_service_sans_unite_de_travail_ouvre_sa_transaction(banc):
    mien = profil_id(banc.dsn, EMAIL_ETUDIANT)
    peupler(banc.dsn, avec_question(banc, minute(1), "S"))

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            return await service.supprimer_toutes_les_sessions(mien, pool=pool)
        finally:
            await pool.close()

    assert asyncio.run(scenario()) == 1 and comptes(banc.dsn) == (0, 0, 0)


def test_evenement_journalise_sans_contenu_ni_identifiant_en_clair(banc, caplog):
    mien = profil_id(banc.dsn, EMAIL_ETUDIANT)
    peupler(banc.dsn, avec_question(banc, minute(1), "Titre secret 4-8"))
    with caplog.at_level(logging.DEBUG):
        assert historique(banc).json() == {"supprimees": 1}
    lignes = [r.getMessage() for r in caplog.records if "historique_supprime" in r.getMessage()]
    assert len(lignes) == 1 and "supprimees=1" in lignes[0] and str(mien) not in lignes[0]
    texte = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("app"))
    assert CANARI not in texte and "Titre secret" not in texte and str(mien) not in texte


def test_historique_supprime_pendant_un_flux_rien_n_est_ecrit(fabrique_reelle):  # noqa: F811
    from tests.test_recherche_generation import evenements_http  # noqa: PLC0415

    banc = fabrique_reelle()
    sid = creer(banc)

    def tout_supprimer():
        with psycopg.connect(banc.dsn_app, autocommit=True) as c:
            c.execute("DELETE FROM sessions WHERE proprietaire_id = %s", (profil_id(banc.dsn, EMAIL_ETUDIANT),))

    banc.llm.avant_flux = tout_supprimer
    evenements = evenements_http(envoyer(banc, sid, "Question"))
    assert evenements[-1] == ("erreur", {"type": "panne", "code": "SESSION_SUPPRIMEE"})
    assert comptes(banc.dsn) == (0, 0, 0)


def test_contrat_openapi_de_la_suppression_de_l_historique():
    schema = construire_schema()
    operation = schema["paths"]["/api/v1/me/sessions"]["delete"]
    assert {"200", "401", "403", "422", "503"} <= set(operation["responses"])
    assert not operation.get("parameters") and "requestBody" not in operation
    reponse = schema["components"]["schemas"]["HistoriqueSupprimeReponse"]
    assert set(reponse["properties"]) == {"supprimees"}


def test_la_session_creee_apres_la_suppression_est_neuve(banc):
    avec_question(banc, minute(1))
    assert historique(banc).json() == {"supprimees": 1}
    nouvelle = creer(banc)  # l'Accueil permet immédiatement de recommencer
    assert banc.client.get(f"{URL}/{nouvelle}/messages", headers=banc.etudiant).json()["items"] == []
