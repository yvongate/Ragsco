"""Story 4.6 (backend) : migration 0019 et `GET /api/v1/sessions?q=` (recherche par titre et par contenu)."""

import logging
import uuid

import psycopg
import pytest

from app.openapi_export import construire_schema
from tests.test_sessions_liste import avec_question, fixer, ids, liste, minute  # noqa: F401
from tests.test_sessions_lecture import inserer
from tests.test_sessions_questions import (  # noqa: F401  (fixtures et aides réutilisées)
    EMAIL_AUTRE,
    EMAIL_ETUDIANT,
    URL,
    banc,
    creer,
    fabrique,
    profil_id,
)
from tests.test_profil_auth import auth, base_migree, claims, cle_ec, cle_rsa, construire, lire  # noqa: F401


def session(banc, instant, titre="Titre", question="Question", reponse=None, entetes=None, statut="ok"):
    """Session avec une question (et une réponse facultative) ; `titre` posé directement."""
    sid = creer(banc, entetes)
    inserer(banc.dsn, sid, "utilisateur", question, "ok", instant)
    if reponse is not None:
        inserer(banc.dsn, sid, "assistant", "" if statut == "retiree" else reponse, statut, instant)  # retiree : contenu vide (0022)
    fixer(banc.dsn, sid, instant, titre)
    return sid


def chercher(banc, q, entetes=None, **params):
    return banc.client.get(URL, params={"q": q, **params}, headers=entetes or banc.etudiant)


# --------------------------------------------------------------------------- migration 0019


def test_migration_0019_fonction_index_et_droits(base_migree):
    dsn, _ = base_migree
    assert ("0019",) in lire(dsn, "SELECT version FROM schema_migrations ORDER BY 1")
    assert lire(dsn, "SELECT unaccent_immuable('Éléphant à l''œil')")[0][0].startswith("Elephant a l")
    assert lire(dsn, "SELECT provolatile FROM pg_proc WHERE proname = 'unaccent_immuable'") == [("i",)]
    defs = dict(lire(dsn, "SELECT indexname, indexdef FROM pg_indexes WHERE indexname IN ('messages_contenu_fts_idx', 'sessions_titre_fts_idx')"))
    assert set(defs) == {"messages_contenu_fts_idx", "sessions_titre_fts_idx"}
    assert all("USING gin" in d and "to_tsvector('french'::regconfig, unaccent_immuable(" in d for d in defs.values())
    assert "coalesce(titre" in defs["sessions_titre_fts_idx"].lower()
    colonnes = {c for (c,) in lire(dsn, "SELECT column_name FROM information_schema.columns WHERE table_name = 'sessions'")}
    assert colonnes == {"id", "proprietaire_id", "titre", "cree_le", "maj_le", "resume", "resume_jusqu_au_message_id", "version_resume"}
    execute = lire(
        dsn,
        "SELECT grantee::regrole::text FROM aclexplode((SELECT proacl FROM pg_proc WHERE proname = 'unaccent_immuable')) "
        "WHERE privilege_type = 'EXECUTE'",
    )
    roles = {r for (r,) in execute}
    assert "ragsco_app" in roles and not roles & {"anon", "authenticated", "-"}


# --------------------------------------------------------------------------- plein texte et sous-chaîne


def test_plein_texte_accents_pluriels_casse_et_mots_de_liaison(banc):
    a = session(banc, minute(1), "Cours", "Parle-moi des routeurs", "Un réseau étendu relie les sites.")
    b = session(banc, minute(2), "Autre", "Bonjour", "Rien à voir")
    for q in ("routeur", "ROUTEURS", "reseau", "RÉSEAUX", "etendu", "étendu", "le réseau", "les réseaux de la"):
        assert ids(chercher(banc, q)) == [a], q
    assert ids(chercher(banc, "bonjour")) == [b]
    assert chercher(banc, "inexistantzzz").json() == {"items": [], "next_cursor": None}


def test_titre_plein_texte_et_sous_chaine_insensible_casse_et_accents(banc):
    a = session(banc, minute(1), "Électromagnétisme appliqué")
    b = session(banc, minute(2), "Cours de mathématiques")
    assert ids(chercher(banc, "electromagnetisme")) == [a]
    assert ids(chercher(banc, "ÉLECTRO")) == [a]  # sous-chaîne
    assert ids(chercher(banc, "thématiq")) == [b]
    assert ids(chercher(banc, "  MATHEMATIQUES  ")) == [b]


def test_echappement_des_caracteres_speciaux_like(banc):
    pourcent = session(banc, minute(1), "Remise 100% garantie")
    soulign = session(banc, minute(2), "fichier zorglub_1 final")
    autre = session(banc, minute(3), "fichier zorglubX1 final")
    antislash = session(banc, minute(4), "chemin C:\\dossier\\fichier")
    assert ids(chercher(banc, "100%")) == [pourcent]
    assert ids(chercher(banc, "zorglub_1")) == [soulign]
    assert ids(chercher(banc, "C:\\dossier")) == [antislash]
    for q in ("%", "_", "\\", "%%", "_%"):
        assert chercher(banc, q).json()["items"] == [], q  # jamais « tout correspond »
    assert autre not in ids(chercher(banc, "zorglub_1"))


def test_les_messages_non_ok_masques_et_sessions_vides_ne_produisent_aucun_resultat(banc):
    mot = "pamplemousse"
    for i, statut in enumerate(("erreur", "interrompue", "retiree", "en_generation")):
        session(banc, minute(i), f"Session {i}", "Question neutre", f"Le {mot} est un fruit", statut=statut)
    inutile = session(banc, minute(10), "Q inutile", "Question neutre")
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, masquee, message_utilisateur_id) "
            "SELECT %s, 'assistant', %s, 'ok', true, id FROM messages WHERE session_id = %s AND role = 'utilisateur'",
            (inutile, f"{mot} masqué", inutile),
        )
    vide = creer(banc)
    fixer(banc.dsn, vide, minute(11), f"Titre {mot} sans question")
    question_en_erreur = creer(banc)
    inserer(banc.dsn, question_en_erreur, "utilisateur", f"Un {mot} ?", "erreur", minute(12))
    assert chercher(banc, mot).json() == {"items": [], "next_cursor": None}
    ok = session(banc, minute(13), "Fruits", f"Parle du {mot}")
    assert ids(chercher(banc, mot)) == [ok]


def test_la_question_de_l_etudiant_est_cherchee_et_la_reponse_aussi(banc):
    q = session(banc, minute(1), "A", "Qu'est-ce qu'un bananier ?", "Une plante.")
    r = session(banc, minute(2), "B", "Question", "Le bananier est une herbe géante.")
    assert set(ids(chercher(banc, "bananier"))) == {q, r}
    assert ids(chercher(banc, "bananier"))[0] == r  # tri maj_le décroissant


def test_or_minuscule_et_titres_contenant_or_restent_des_termes(banc):
    a = session(banc, minute(1), "Mon ordinateur portable")
    b = session(banc, minute(2), "Le cours d'or et d'argent")
    assert ids(chercher(banc, "ordinateur")) == [a]
    assert ids(chercher(banc, "or")) == [b, a]  # sous-chaîne « or » dans les deux titres


def test_termes_negatifs_seuls_court_circuitent_sans_requete_sql(banc, monkeypatch):
    from app.modules.sessions import repository, service

    session(banc, minute(1), "Cours", "Q", "bananier")
    appels = []

    async def espion(*a, **k):
        appels.append(a)
        return []

    monkeypatch.setattr(repository, "rechercher_sessions", espion)
    for q in ("-bananier", "-a -b", '-"deux mots"', "OR -x"):
        assert service.recherche_sans_terme(q), q
        assert chercher(banc, q).json() == {"items": [], "next_cursor": None}
    assert appels == []
    for q in ("bananier -x", "sous-marin", "or", "ordinateur -x", '"deux mots" -y'):
        assert not service.recherche_sans_terme(q), q
    chercher(banc, "bananier -x")
    assert len(appels) == 1  # un terme positif : la requête part


def test_delai_maximal_de_la_recherche_dans_la_transaction_seulement(banc):
    import asyncio

    from psycopg.rows import dict_row

    from app.modules.sessions import repository

    async def aller():
        async with await psycopg.AsyncConnection.connect(banc.dsn_app, row_factory=dict_row) as c:
            async with c.transaction():
                await repository.rechercher_sessions(c, uuid.uuid4(), "x", "%x%", 10, None)
                dedans = (await (await c.execute("SHOW statement_timeout")).fetchone())["statement_timeout"]
            dehors = (await (await c.execute("SHOW statement_timeout")).fetchone())["statement_timeout"]
        return dedans, dehors

    dedans, dehors = asyncio.run(aller())
    assert dedans == "5s" and dehors != "5s"


def test_operateurs_et_signes_seuls_donnent_une_liste_vide(banc):
    session(banc, minute(1), "Titre - avec tiret", "Question", "Réponse")
    for q in ('"', "-", "OR", '" - OR "', "()", "&|!", '""', "-bananier", "-un -deux", '-"deux mots"', "- - -"):
        r = chercher(banc, q)
        assert r.status_code == 200 and r.json() == {"items": [], "next_cursor": None}, (q, r.text)


@pytest.mark.parametrize(
    "q",
    ["'; DROP TABLE sessions; --", "' OR '1'='1", "a & b | !c", "a:*", "(((", "\"non fermé", "-exclu OR", "é\u0301", "<script>alert(1)</script>", "🙂", "a" * 100],
)
def test_texte_hostile_ne_provoque_ni_500_ni_effet(banc, q):
    sid = session(banc, minute(1), "Titre", "Question", "Réponse")
    r = chercher(banc, q)
    assert r.status_code == 200, (q, r.text)
    assert lire(banc.dsn, "SELECT count(*) FROM sessions WHERE id = %s", (sid,)) == [(1,)]


# --------------------------------------------------------------------------- bornes et pagination


def test_bornes_de_q(banc):
    a = session(banc, minute(1), "Alpha")
    assert chercher(banc, "x" * 100).status_code == 200
    assert chercher(banc, "  " + "x" * 100 + "  ").status_code == 200  # espaces de bord retirés avant la borne
    r = chercher(banc, "x" * 101)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE"
    assert chercher(banc, "é" * 101).status_code == 422
    assert chercher(banc, "a\x00b").status_code == 422
    assert chercher(banc, "x" * 1001).status_code == 422
    assert ids(chercher(banc, "")) == [a] and ids(chercher(banc, "   ")) == [a]  # liste complète
    assert ids(banc.client.get(URL, headers=banc.etudiant)) == [a]


def test_pagination_avec_q_sans_repetition_ni_omission(banc):
    attendus = [session(banc, minute(i), f"Cours {i}", "Q", "réponse sur le bananier") for i in range(7)]
    session(banc, minute(20), "Autre", "Q", "rien")
    vus, curseur = [], None
    while True:
        params = {"limite": 3} | ({"curseur": curseur} if curseur else {})
        r = chercher(banc, "bananier", **params)
        assert r.status_code == 200
        vus += ids(r)
        curseur = r.json()["next_cursor"]
        if curseur is None:
            break
        assert len(ids(r)) == 3
    assert vus == list(reversed(attendus))
    assert chercher(banc, "bananier", curseur="!!!").status_code == 422


def test_resultats_au_meme_format_que_la_liste(banc):
    sid = session(banc, minute(1), "Un titre", "Q", "bananier")
    item = chercher(banc, "bananier").json()["items"][0]
    assert set(item) == {"id", "titre", "cree_le", "maj_le"} and item["id"] == sid


# --------------------------------------------------------------------------- isolation, droits, journaux


def test_isolation_entre_deux_etudiants_sur_les_deux_tables(banc):
    a1 = session(banc, minute(1), "Cours", "Q", "Le bananier pousse.")
    a2 = session(banc, minute(2), "Mon bananier", "Q")  # titre
    b1 = session(banc, minute(3), "Cours B", "Q", "Le bananier de B et l'hyperviseur.", entetes=banc.autre)
    b2 = session(banc, minute(4), "Hyperviseur B", "Q", entetes=banc.autre)
    b3 = session(banc, minute(5), "Mon bananier B", "Q", entetes=banc.autre)
    reponse_a = chercher(banc, "bananier")
    assert set(ids(reponse_a)) == {a1, a2} and "Cours B" not in reponse_a.text
    reponse_b = chercher(banc, "bananier", entetes=banc.autre)
    assert set(ids(reponse_b)) == {b1, b3}
    for mot in ("hyperviseur", "HYPERVISEUR", "hyperv"):
        r = chercher(banc, mot)
        assert r.status_code == 200 and r.json() == {"items": [], "next_cursor": None}, mot
    # Un mot absent partout donne exactement la même réponse que le mot propre à B.
    inconnu = chercher(banc, "zzzabsentzzz")
    assert inconnu.json() == chercher(banc, "hyperviseur").json() and inconnu.headers["content-type"] == chercher(banc, "hyperviseur").headers["content-type"]
    assert set(ids(chercher(banc, "hyperviseur", entetes=banc.autre))) == {b1, b2}
    # Le curseur d'un étudiant ne donne jamais les sessions de l'autre.
    curseur_b = chercher(banc, "bananier", entetes=banc.autre, limite=1).json()["next_cursor"]
    assert set(ids(chercher(banc, "bananier", curseur=curseur_b))) <= {a1, a2}


def test_administrateur_desactive_et_sans_jeton(banc):
    session(banc, minute(1), "Alpha")
    r = chercher(banc, "alpha", entetes=banc.admin)
    assert r.status_code == 403 and r.json()["code"] == "ACCES_REFUSE" and "alpha" not in r.text.lower().replace("acces_refuse", "")
    r = banc.client.get(URL, params={"q": "alpha"})
    assert r.status_code == 401 and r.json()["code"] == "CONNEXION_EXPIREE"
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("UPDATE profils SET actif = false WHERE email = %s", (EMAIL_ETUDIANT,))
    assert chercher(banc, "alpha").status_code == 403


def test_le_texte_de_la_recherche_n_est_jamais_journalise(banc, caplog):
    secret = "motsecretXYZ"
    session(banc, minute(1), f"Titre {secret}", "Q", f"Réponse {secret}")
    with caplog.at_level(logging.DEBUG):
        assert len(ids(chercher(banc, secret))) == 1
        assert chercher(banc, secret + "x" * 100).status_code == 422
        assert chercher(banc, f"{secret} OR '; --").status_code == 200
        assert chercher(banc, f"{secret}\x00").status_code == 422
        chercher(banc, secret, curseur="invalide!!")
    # Les journaux du client de test (httpx) ne sont pas ceux du serveur.
    serveur = [r for r in caplog.records if not r.name.startswith(("httpx", "httpcore"))]
    texte = " ".join(f"{r.name} {r.args} {r.getMessage()} {getattr(r, 'exc_info', '')}" for r in serveur)
    assert secret not in texte and secret.lower() not in texte.lower()
    assert any("Recherche de sessions" in r.getMessage() for r in serveur)  # seul le nombre de résultats


def test_aucune_route_admin_ne_recherche_dans_les_sessions():
    chemins = construire_schema()["paths"]
    assert not [p for p in chemins if "/admin" in p and ("session" in p.lower() or "recherche" in p.lower())]


def test_contrat_openapi_de_la_recherche():
    operation = construire_schema()["paths"]["/api/v1/sessions"]["get"]
    parametres = {p["name"]: p for p in operation["parameters"]}
    assert set(parametres) == {"limite", "curseur", "q"} and parametres["q"]["required"] is False
    assert {"200", "401", "403", "422", "503"} <= set(operation["responses"])


# --------------------------------------------------------------------------- plan d'exécution


def test_plan_d_execution_utilise_les_index_plein_texte(banc):
    from app.modules.sessions.repository import SQL_RECHERCHE_SESSIONS

    proprietaires = [uuid.uuid4() for _ in range(20)]
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        for p in proprietaires:
            c.execute("INSERT INTO profils (id, email) VALUES (%s, %s)", (p, f"{p}@x.fr"))
        c.execute(
            "INSERT INTO sessions (proprietaire_id, titre, maj_le) "
            "SELECT p.id, 'Titre numéro ' || g, now() - g * interval '1 minute' "
            "FROM (SELECT unnest(%s::uuid[]) AS id) p, generate_series(1, 50) g",
            (proprietaires,),
        )
        c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) "
            "SELECT id, 'utilisateur', CASE WHEN row_number() OVER () <= 3 THEN 'Question sur le bananier rarissime' "
            "ELSE 'Question ordinaire ' || md5(id::text) || ' sur les réseaux' END, 'ok', gen_random_uuid() FROM sessions"
        )
        c.execute("UPDATE sessions SET titre = 'Anatomie zygomatique' WHERE id IN (SELECT id FROM sessions ORDER BY id LIMIT 2)")
        c.execute("ANALYZE sessions")
        c.execute("ANALYZE messages")
        nombre = c.execute("SELECT count(*) FROM sessions").fetchone()[0]
        assert nombre >= 1000
        params = {
            "q": "bananier",
            "motif": "%bananier%",
            "proprietaire": proprietaires[0],
            "maj": None,
            "id": None,
            "limite": 31,
        }
        def plan_de(requete, parametres):
            return "\n".join(ligne[0] for ligne in c.execute("EXPLAIN " + requete, parametres).fetchall())

        # Branche contenu : l'index GIN des messages sert un mot rare, sans parcourir `messages`.
        plan = plan_de(SQL_RECHERCHE_SESSIONS, params)
        assert "messages_contenu_fts_idx" in plan, plan
        assert "Seq Scan on messages" not in plan, plan
        # Branche titre en plein texte : l'index GIN de `sessions` est utilisable (parcours séquentiel interdit pour le prouver).
        titre = (
            "SELECT id FROM sessions WHERE "
            "to_tsvector('french', unaccent_immuable(coalesce(titre, ''))) @@ websearch_to_tsquery('french', unaccent_immuable(%(q)s))"
        )
        c.execute("SET enable_seqscan = off")
        plan_titre = plan_de(titre, {"q": "zygomatique"})
        assert "sessions_titre_fts_idx" in plan_titre, plan_titre
        c.execute("SET enable_seqscan = on")
        # Branche sous-chaîne (LIKE) : aucun index plein texte ; elle parcourt les sessions du seul propriétaire.
        like = (
            "SELECT id FROM sessions WHERE proprietaire_id = %(p)s AND "
            "lower(unaccent_immuable(coalesce(titre, ''))) LIKE lower(unaccent_immuable(%(m)s)) ESCAPE '\'"
        )
        plan_like = plan_de(like, {"p": proprietaires[0], "m": "%numéro%"})
        assert "Index" in plan_like and "proprietaire_id" in plan_like, plan_like


def test_anon_et_authenticated_n_ont_pas_execute_sur_la_fonction(base_vierge, url_admin_postgres):
    """Simule les droits par défaut de Supabase (EXECUTE accordé à `anon` et `authenticated` sur toute nouvelle fonction) :
    la migration 0019 les retire explicitement. Les rôles créés par le test sont supprimés ensuite."""
    from app.migrate import appliquer_migrations

    crees = []
    with psycopg.connect(url_admin_postgres, autocommit=True) as admin:
        for role in ("anon", "authenticated"):
            if not admin.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone():
                admin.execute(f"CREATE ROLE {role} NOLOGIN")
                crees.append(role)
    try:
        with psycopg.connect(base_vierge, autocommit=True) as c:
            c.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT EXECUTE ON FUNCTIONS TO anon, authenticated")
        appliquer_migrations(base_vierge)
        with psycopg.connect(base_vierge, autocommit=True) as c:
            for role in ("anon", "authenticated"):
                droit = c.execute("SELECT has_function_privilege(%s, 'unaccent_immuable(text)', 'EXECUTE')", (role,))
                assert droit.fetchone() == (False,), role
            droit = c.execute("SELECT has_function_privilege('ragsco_app', 'unaccent_immuable(text)', 'EXECUTE')")
            assert droit.fetchone() == (True,)
    finally:
        with psycopg.connect(base_vierge, autocommit=True) as c:
            for role in crees:
                c.execute(f"DROP OWNED BY {role}")
        with psycopg.connect(url_admin_postgres, autocommit=True) as admin:
            for role in crees:
                admin.execute(f"DROP ROLE {role}")
