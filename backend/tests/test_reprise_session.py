"""Story 4.2 (backend) : pagination de `GET /api/v1/sessions/{id}/messages`, reprise d'une Session avec son contexte
(reconnexion, second jeton), absence de fuite entre Sessions et `404` identique."""

import asyncio
import base64
import datetime
import json
import uuid

import psycopg
import pytest

from app.core.deps import creer_pool
from app.modules.sessions import repository, service
from app.openapi_export import construire_schema
from tests.fakes.session_auth_faux import EtatSession
from tests.test_profil_auth import auth, base_migree, claims, cle_ec, cle_rsa, construire, lire  # noqa: F401
from tests.test_recherche_generation import (  # noqa: F401
    collecter,
    evenements_http,
    fabrique_reelle,
)
from tests.test_roles import jeton_github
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


def page(banc, sid, entetes=None, **params):
    return banc.client.get(f"{URL}/{sid}/messages", params=params, headers=entetes or banc.etudiant)


def contenus(reponse):
    return [m["contenu"] for m in reponse.json()["items"]]


def semer(banc, echanges=5, entetes=None):
    """Session avec `echanges` paires `Q{i}` / `R{i}` (`ok`), une par deux minutes."""
    sid = creer(banc, entetes)
    for i in range(echanges):
        inserer(banc.dsn, sid, "utilisateur", f"Q{i}", "ok", minute(2 * i))
        inserer(banc.dsn, sid, "assistant", f"R{i}", "ok", minute(2 * i + 1))
    return sid


def parcourir(banc, sid, limite, entetes=None):
    """Toutes les pages, de la plus récente à la plus ancienne ; renvoie la liste des réponses JSON."""
    pages, avant = [], None
    while True:
        params = {"limite": limite, **({"avant": avant} if avant else {})}
        r = page(banc, sid, entetes, **params)
        assert r.status_code == 200, r.text
        pages.append(r.json())
        avant = r.json()["next_cursor"]
        if avant is None:
            return pages
        assert len(pages) < 50


# --------------------------------------------------------------------------- pagination


def test_derniere_page_commence_par_une_question_et_garde_l_ordre(banc):
    sid = semer(banc)
    r = page(banc, sid, limite=3)
    assert r.status_code == 200
    # les 3 derniers messages sont R3, Q4, R4 : la page commence par une Réponse, la question Q3 est ajoutée
    assert contenus(r) == ["Q3", "R3", "Q4", "R4"]
    assert [m["role"] for m in r.json()["items"]] == ["utilisateur", "assistant", "utilisateur", "assistant"]
    assert r.json()["next_cursor"] is not None


def test_page_antérieure_par_curseur_sans_doublon_ni_omission(banc):
    sid = semer(banc)
    pages = parcourir(banc, sid, 3)
    assert [contenus_de(p) for p in pages] == [["Q3", "R3", "Q4", "R4"], ["Q1", "R1", "Q2", "R2"], ["Q0", "R0"]]
    assert pages[-1]["next_cursor"] is None
    tout = [c for p in reversed(pages) for c in contenus_de(p)]
    assert tout == [f"{r}{i}" for i in range(5) for r in "QR"]
    for p in pages:
        assert p["items"][0]["role"] == "utilisateur"


def contenus_de(corps):
    return [m["contenu"] for m in corps["items"]]


@pytest.mark.parametrize("limite", [1, 2, 4, 5, 10, 11, 100])
def test_toute_taille_de_page_reconstitue_la_conversation(banc, limite):
    sid = semer(banc, 5)
    pages = parcourir(banc, sid, limite)
    tout = [m["id"] for p in reversed(pages) for m in p["items"]]
    assert len(tout) == 10 and len(set(tout)) == 10
    assert [contenus_de(p)[0][0] for p in pages] == ["Q"] * len(pages)  # chaque page commence par une question


def test_limite_par_defaut_50_maximum_100(banc):
    sid = creer(banc)
    for i in range(120):
        inserer(banc.dsn, sid, "utilisateur", f"Q{i:03d}", "ok", minute(i))
    defaut = page(banc, sid)
    assert len(defaut.json()["items"]) == 50 and defaut.json()["next_cursor"] is not None
    assert contenus(defaut)[0] == "Q070" and contenus(defaut)[-1] == "Q119"
    assert len(page(banc, sid, limite=100).json()["items"]) == 100
    suivante = page(banc, sid, limite=100, avant=page(banc, sid, limite=100).json()["next_cursor"])
    assert len(suivante.json()["items"]) == 20 and suivante.json()["next_cursor"] is None


def test_conversation_courte_sans_curseur_et_forme_des_items_inchangee(banc):
    sid = semer(banc, 2)
    r = page(banc, sid)
    assert r.json()["next_cursor"] is None and len(r.json()["items"]) == 4
    assert set(r.json()["items"][1]) >= {
        "id", "role", "contenu", "statut", "cree_le", "decision", "issue", "web_non_consulte", "evaluation",
        "masquee", "remplace_message_id", "sources",
    }
    # un client qui ignore `next_cursor` et n'envoie aucun paramètre lit la dernière page
    assert banc.client.get(f"{URL}/{sid}/messages", headers=banc.etudiant).json()["items"] == r.json()["items"]


def test_session_vide_et_page_vide_apres_le_premier_message(banc):
    vide = creer(banc)
    assert page(banc, vide).json() == {"items": [], "next_cursor": None}
    sid = semer(banc, 1)
    premiere = page(banc, sid, limite=1)  # limite 1 : R0 puis sa question Q0
    assert contenus(premiere) == ["Q0", "R0"] and premiere.json()["next_cursor"] is None


@pytest.mark.parametrize("params", [{"limite": 0}, {"limite": 101}, {"limite": -1}, {"limite": "x"}, {"avant": "x" * 301}])
def test_parametres_invalides_422(banc, params):
    sid = semer(banc, 1)
    r = page(banc, sid, **params)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE"


def curseur_brut(valeur) -> str:
    return base64.urlsafe_b64encode(json.dumps(valeur).encode()).decode().rstrip("=")


def test_curseurs_invalides_422_sans_detail(banc):
    sid = semer(banc, 3)
    valide = page(banc, sid, limite=2).json()["next_cursor"]
    autre = semer(banc, 3)
    instant = minute(1).isoformat()
    invalides = [
        "!!!", "", valide[:-4], "a" * 40, curseur_brut("texte"), curseur_brut([]), curseur_brut([sid, instant, 0]),
        curseur_brut([sid, "pas-une-date", 0, str(uuid.uuid4())]), curseur_brut([sid, "2026-11-01T10:00:00", 0, str(uuid.uuid4())]),
        curseur_brut([sid, instant, 2, str(uuid.uuid4())]), curseur_brut([sid, instant, True, str(uuid.uuid4())]),
        curseur_brut([sid, instant, 0, "pas-un-uuid"]), curseur_brut([1, instant, 0, str(uuid.uuid4())]),
        curseur_brut([str(autre), instant, 0, str(uuid.uuid4())]),  # curseur d'une autre Session
    ]
    for curseur in invalides:
        if curseur == "":
            continue  # `avant=` vide = absent
        r = page(banc, sid, avant=curseur)
        assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE", curseur
        assert curseur not in r.text
    assert page(banc, sid, avant=valide).status_code == 200
    assert page(banc, autre, avant=valide).status_code == 422  # un curseur n'est valable que pour sa Session


def test_messages_masques_et_en_generation_exclus_des_pages(banc):
    sid = creer(banc)
    q = inserer(banc.dsn, sid, "utilisateur", "Q0", "ok", minute(0))
    inserer(banc.dsn, sid, "assistant", "R0-erreur", "erreur", minute(1))
    inserer(banc.dsn, sid, "utilisateur", "Q1", "ok", minute(2))
    inserer(banc.dsn, sid, "assistant", "R1", "ok", minute(3))
    # réponse en génération (récente : jamais reclassée) et réponse masquée (remplacée par une régénération)
    maintenant = datetime.datetime.now(datetime.timezone.utc)
    inserer(banc.dsn, sid, "utilisateur", "Q2", "ok", maintenant - datetime.timedelta(seconds=5))
    inserer(banc.dsn, sid, "assistant", "R2-en-generation", "en_generation", maintenant - datetime.timedelta(seconds=4))
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        r1 = c.execute("SELECT id FROM messages WHERE contenu = 'R1'").fetchone()[0]
        c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, message_utilisateur_id, remplace_message_id, cree_le) "
            "SELECT session_id, 'assistant', 'R1-bis', 'ok', message_utilisateur_id, %s, cree_le + interval '1 second' "
            "FROM messages WHERE id = %s",
            (r1, r1),
        )
        c.execute("UPDATE messages SET masquee = true WHERE id = %s", (r1,))
    pages = parcourir(banc, sid, 2)
    tout = [c for p in reversed(pages) for c in contenus_de(p)]
    assert tout == ["Q0", "R0-erreur", "Q1", "R1-bis", "Q2"]
    assert all("R1'" != c and c != "R1" and "en-generation" not in c for c in tout)
    assert q  # la question de la première réponse existe


def test_sources_et_evaluation_presentes_dans_la_page_demandee_seulement(banc):
    sid = creer(banc)
    inserer(banc.dsn, sid, "utilisateur", "Q0", "ok", minute(0))
    ancienne = inserer(banc.dsn, sid, "assistant", "R0", "en_generation", minute(1))
    inserer(banc.dsn, sid, "utilisateur", "Q1", "ok", minute(2))
    recente = inserer(banc.dsn, sid, "assistant", "R1", "en_generation", minute(3))
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        for mid, titre in ((ancienne, "Ancienne"), (recente, "Récente")):  # un message `ok` n'est plus modifiable : finalisé ici
            c.execute("UPDATE messages SET statut = 'ok', decision = 'web', issue = 'ok' WHERE id = %s", (mid,))
            c.execute("UPDATE messages SET evaluation = 'positive' WHERE id = %s", (mid,))
            c.execute(
                "INSERT INTO sources_citees (message_id, ordre, type, titre, url, domaine) "
                "VALUES (%s, 1, 'web', %s, 'https://a.example.org/', 'a.example.org')",
                (mid, titre),
            )
    derniere = page(banc, sid, limite=2)
    assert contenus(derniere) == ["Q1", "R1"]
    reponse = derniere.json()["items"][1]
    assert [s["titre"] for s in reponse["sources"]] == ["Récente"] and reponse["evaluation"] == "positive"
    assert derniere.json()["items"][0]["sources"] == []
    plus_ancienne = page(banc, sid, limite=2, avant=derniere.json()["next_cursor"])
    assert contenus(plus_ancienne) == ["Q0", "R0"]
    assert [s["titre"] for s in plus_ancienne.json()["items"][1]["sources"]] == ["Ancienne"]
    assert plus_ancienne.json()["items"][1]["evaluation"] == "positive"


def test_reponse_retiree_sans_texte_dans_une_page(banc):
    sid = creer(banc)
    inserer(banc.dsn, sid, "utilisateur", "Q0", "ok", minute(0))
    inserer(banc.dsn, sid, "assistant", "", "retiree", minute(1))
    r = page(banc, sid, limite=1)
    assert "TEXTE-RETIRE" not in r.text and r.json()["items"][1]["statut"] == "retiree"


def test_date_egale_question_avant_reponse_et_pages_sans_perte(banc):
    sid = creer(banc)
    for i in range(3):  # trois paires créées au MÊME instant : l'ordre est question, réponse, puis `id`
        inserer(banc.dsn, sid, "utilisateur", f"Q{i}", "ok", minute(0))
        inserer(banc.dsn, sid, "assistant", f"R{i}", "ok", minute(0))
    for limite in (1, 2, 3, 4):
        pages = parcourir(banc, sid, limite)
        tout = [m["id"] for p in reversed(pages) for m in p["items"]]
        assert len(tout) == 6 and len(set(tout)) == 6
        roles = [m["role"] for p in reversed(pages) for m in p["items"]]
        assert roles[0] == "utilisateur"
        assert contenus(page(banc, sid, limite=100)) == contenus(page(banc, sid, limite=100))


def test_ordre_chronologique_des_paires_creees_dans_la_meme_transaction(banc):
    sid = creer(banc)
    for texte in ("Première ?", "Deuxième ?", "Troisième ?"):
        assert envoyer(banc, sid, texte).status_code == 200
    items = page(banc, sid, limite=100).json()["items"]
    assert [m["role"] for m in items] == ["utilisateur", "assistant"] * 3
    assert [m["contenu"] for m in items if m["role"] == "utilisateur"] == ["Première ?", "Deuxième ?", "Troisième ?"]
    dates = [m["cree_le"] for m in items]
    assert dates == sorted(dates)
    # la session reprise remonte en tête de la liste (story 4.1)
    autre = creer(banc)
    assert envoyer(banc, autre, "Autre ?").status_code == 200
    assert envoyer(banc, sid, "Quatrième ?").status_code == 200
    liste = banc.client.get(URL, headers=banc.etudiant).json()["items"]
    assert [s["id"] for s in liste][:2] == [sid, autre]
    assert [m["contenu"] for m in page(banc, sid, limite=100).json()["items"]][-2] == "Quatrième ?"


# --------------------------------------------------------------------------- reclassement à 5 minutes (3.13a, réutilisé)


def test_generation_orpheline_reclassee_en_erreur_par_get_et_visible_dans_la_page(banc):
    sid = creer(banc)
    inserer(banc.dsn, sid, "utilisateur", "Q0", "ok", minute(0))
    ancienne = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=10)
    recente = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=30)
    inserer(banc.dsn, sid, "assistant", "partiel", "en_generation", ancienne)
    r = page(banc, sid)
    items = r.json()["items"]
    assert [(m["role"], m["statut"], m["contenu"]) for m in items] == [("utilisateur", "ok", "Q0"), ("assistant", "erreur", "partiel")]
    # génération récente : toujours invisible, jamais reclassée
    sid2 = creer(banc)
    inserer(banc.dsn, sid2, "utilisateur", "Q0", "ok", recente)
    inserer(banc.dsn, sid2, "assistant", "en cours", "en_generation", recente + datetime.timedelta(seconds=1))
    assert [m["role"] for m in page(banc, sid2).json()["items"]] == ["utilisateur"]
    assert lire(banc.dsn, "SELECT statut FROM messages WHERE session_id = %s AND role = 'assistant'", (sid2,)) == [("en_generation",)]


# --------------------------------------------------------------------------- 404 identique et isolation


def test_404_strictement_identique_pour_autrui_inconnue_supprimee_et_mal_formee(banc):
    d_autrui = semer(banc, 2, entetes=banc.autre)
    supprimee = semer(banc, 1)
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("DELETE FROM sessions WHERE id = %s", (supprimee,))
    curseur_autrui = page(banc, d_autrui, banc.autre, limite=1).json()["next_cursor"]
    identifiants = [d_autrui, str(uuid.uuid4()), supprimee, "abc", "123", "00000000-0000-0000-0000-000000000000", "%20", "x" * 200]
    reponses = []
    for identifiant in identifiants:
        for params in ({}, {"limite": 10}):
            reponses.append(page(banc, identifiant, **params))
    reponses.append(page(banc, d_autrui, avant=curseur_autrui))  # curseur VALIDE d'une session d'autrui : toujours 404 (ou 422 si lié)
    for r in reponses[:-1]:
        assert r.status_code == 404
        assert r.json()["code"] == "SESSION_INTROUVABLE"
    corps = {json.dumps({k: v for k, v in r.json().items() if k != "request_id"}, sort_keys=True) for r in reponses[:-1]}
    assert len(corps) == 1, corps
    assert {r.headers["content-type"] for r in reponses[:-1]} == {"application/json"}
    assert reponses[-1].status_code in (404, 422) and page(banc, d_autrui, avant=curseur_autrui).status_code != 200


def test_isolation_par_proprietaire_de_chaque_lecture(base_migree, banc):
    sid_a = semer(banc, 3)
    proprietaire_a = uuid.UUID(str(profil_id(banc.dsn, EMAIL_ETUDIANT)))
    proprietaire_b = uuid.UUID(str(profil_id(banc.dsn, EMAIL_AUTRE)))
    sid = uuid.UUID(sid_a)

    async def lectures():
        pool = creer_pool(base_migree[1])
        await pool.open()
        try:
            async with pool.connection() as c:
                return {
                    "autrui_page": await repository.page_messages(c, sid, proprietaire_b, 10),
                    "autrui_liste": await repository.lister_messages(c, sid, proprietaire_b),
                    "autrui_contexte": await repository.derniers_messages_ok(c, sid, proprietaire_b, 6),
                    "autrui_sources": await repository.lister_sources(c, sid, proprietaire_b),
                    "proprietaire": await repository.page_messages(c, sid, proprietaire_a, 10),
                    "autrui_service": await _service_autrui(c, proprietaire_b, sid),
                }
        finally:
            await pool.close()

    async def _service_autrui(c, proprietaire, sid):
        with pytest.raises(Exception) as erreur:
            await service.page_messages(c, proprietaire, sid, 10, None)
        return erreur.value.code

    lu = asyncio.run(lectures())
    assert lu["autrui_page"] is None and lu["autrui_liste"] is None and lu["autrui_contexte"] is None
    assert lu["autrui_sources"] == [] and lu["autrui_service"] == "SESSION_INTROUVABLE"
    assert len(lu["proprietaire"]) == 6


def test_la_requete_de_page_filtre_le_proprietaire_dans_le_sql():
    import inspect

    source = inspect.getsource(repository.page_messages)
    assert "s.proprietaire_id = %(proprietaire)s" in source and "s.id = %(session)s" in source


def test_administrateur_et_sans_jeton(banc):
    sid = semer(banc, 1)
    assert page(banc, sid, banc.admin).status_code == 403
    assert banc.client.get(f"{URL}/{sid}/messages").status_code == 401


def test_openapi_documente_limite_avant_et_next_cursor():
    schema = construire_schema()
    operation = schema["paths"]["/api/v1/sessions/{session_id}/messages"]["get"]
    parametres = {p["name"]: p for p in operation["parameters"]}
    assert parametres["limite"]["schema"]["default"] == 50 and parametres["limite"]["schema"]["maximum"] == 100
    assert "avant" in parametres and "422" in operation["responses"] and "404" in operation["responses"]
    assert "next_cursor" in schema["components"]["schemas"]["MessagesReponse"]["properties"]


# --------------------------------------------------------------------------- reprise après reconnexion (contexte depuis la base)


def jeton_distinct(cle_ec, dsn, email):
    """Nouveau jeton du MÊME compte (même `sub`), distinct du précédent : autre session d'authentification."""
    return auth(jeton_github(cle_ec, email=email, sub=profil_id(dsn, email), jti=str(uuid.uuid4())))


def test_reprise_apres_deconnexion_et_reconnexion_le_prompt_contient_les_messages_d_origine(fabrique_reelle, cle_ec):
    banc = fabrique_reelle()
    premier_jeton = banc.etudiant["Authorization"].split(" ", 1)[1]
    sid = creer(banc)
    # 1. question (contexte vide : classée aussi depuis la story 5.1, réécriture ignorée) et Réponse `ok`
    evenements_http(envoyer(banc, sid, "Qu'est-ce que le préemptif-ORIGINE ?"))
    assert len(banc.llm.appels_reecriture) == 1
    reponse_origine = lire(banc.dsn, "SELECT contenu FROM messages WHERE session_id = %s AND role = 'assistant'", (sid,))[0][0]
    # 2. déconnexion : le jeton est révoqué (session d'authentification) ; plus aucun accès
    banc.app.state.session_auth.par_jeton[premier_jeton] = EtatSession.REVOQUEE
    assert page(banc, sid).status_code == 401
    # 3. reconnexion avec un autre jeton (autre appareil) : la conversation est relue depuis la base
    nouveau = jeton_distinct(cle_ec, banc.dsn, EMAIL_ETUDIANT)
    assert nouveau != banc.etudiant
    relue = page(banc, sid, nouveau, limite=100)
    assert [m["role"] for m in relue.json()["items"]] == ["utilisateur", "assistant"]
    # 4. question de suivi ambiguë : le contexte vient de la base seule, la réécriture reçoit les messages d'origine
    evenements = evenements_http(envoyer(banc, sid, "Et le coopératif ?", entetes=nouveau))
    assert evenements[0] == ("etape", {"etape": "analyse"})
    assert len(banc.llm.appels_reecriture) == 2
    systeme, utilisateur = banc.llm.appels_reecriture[1]
    assert "préemptif-ORIGINE" in utilisateur and reponse_origine in utilisateur and "Et le coopératif ?" in utilisateur
    # la suite s'ajoute à l'historique, dans l'ordre
    contenus_finaux = contenus(page(banc, sid, nouveau, limite=100))
    assert contenus_finaux[:2] == ["Qu'est-ce que le préemptif-ORIGINE ?", reponse_origine]
    assert contenus_finaux[2] == "Et le coopératif ?" and len(contenus_finaux) == 4


def test_une_nouvelle_session_n_a_aucun_contexte_de_l_ancienne(fabrique_reelle, cle_ec):
    # Adapté (story 5.1) : la question d'une session neuve est classée aussi, mais son appel ne porte aucun contexte.
    banc = fabrique_reelle()
    ancienne = creer(banc)
    evenements_http(envoyer(banc, ancienne, "Question de l'ANCIENNE session ?"))
    assert len(banc.llm.appels_reecriture) == 1
    nouvelle = creer(banc)
    evenements = evenements_http(envoyer(banc, nouvelle, "Et le coopératif ?", entetes=jeton_distinct(cle_ec, banc.dsn, EMAIL_ETUDIANT)))
    assert len(banc.llm.appels_reecriture) == 2
    assert "ANCIENNE" not in banc.llm.appels_reecriture[1][1]  # aucun message `ok` antérieur dans CETTE session
    assert evenements[0] == ("etape", {"etape": "analyse"}) and banc.embedder.appels[-1] == ["Et le coopératif ?"]
    # et la lecture ne mélange pas les sessions
    assert contenus(page(banc, nouvelle, limite=100))[0] == "Et le coopératif ?"
    assert all("ANCIENNE" not in c for c in contenus(page(banc, nouvelle, limite=100)))


def test_le_contexte_croise_deux_sessions_et_deux_etudiants_ne_fuit_jamais(fabrique_reelle, cle_ec):
    banc = fabrique_reelle()
    entetes_b = auth(jeton_github(cle_ec, email=EMAIL_AUTRE))
    assert banc.client.post("/api/v1/me", headers=entetes_b).status_code == 201
    a1, a2, b1 = creer(banc), creer(banc), creer(banc, entetes_b)
    evenements_http(envoyer(banc, a1, "MESSAGE-A1 ?"))
    evenements_http(envoyer(banc, a2, "MESSAGE-A2 ?"))
    evenements_http(envoyer(banc, b1, "MESSAGE-B1 ?", entetes=entetes_b))
    assert len(banc.llm.appels_reecriture) == 3  # story 5.1 : les trois premières questions sont classées, sans contexte
    evenements_http(envoyer(banc, a1, "Et le coopératif ?", entetes=jeton_distinct(cle_ec, banc.dsn, EMAIL_ETUDIANT)))
    evenements_http(envoyer(banc, b1, "Et le suivant ?", entetes=entetes_b))
    (_, pour_a), (_, pour_b) = banc.llm.appels_reecriture[3:]
    assert "MESSAGE-A1" in pour_a and "MESSAGE-A2" not in pour_a and "MESSAGE-B1" not in pour_a
    assert "MESSAGE-B1" in pour_b and "MESSAGE-A1" not in pour_b and "MESSAGE-A2" not in pour_b
    # B ne peut ni lire ni écrire dans la session de A
    assert page(banc, a1, entetes_b).status_code == 404
    assert envoyer(banc, a1, "Intrusion ?", entetes=entetes_b).status_code == 404
