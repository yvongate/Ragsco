"""Story 3.12 (backend) : migration 0015, régénération d'une Réponse et évaluation (`regenerate`, `evaluation`).

Même banc que `test_sessions_questions.py` (faux pipeline, vraie base Postgres, rôle applicatif `ragsco_app`). Aucun appel
réseau. Les échanges sont semés directement en base (dates et statuts maîtrisés) par `inserer` de `test_sessions_lecture`.
"""

import asyncio
import datetime
import json
import shutil
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
import pytest

from app.core.deps import creer_pool
from app.migrate import appliquer_migrations
from app.modules.chat import service as chat_service
from app.modules.sessions import service
from app.core.errors import ErreurApplicative
from app.ports.llm_client import LLMIndisponible
from app.ports.pipeline_reponse import DemandeReponse, EvenementSSE, ProductionSources, SourceWebProduite
from tests.fakes.pipeline_reponse_faux import PipelineFaux
from tests.test_profil_auth import auth, base_migree, cle_ec, cle_rsa, construire, lire  # noqa: F401
from tests.test_roles import ADMIN, jeton_github  # noqa: F401
from tests.test_sessions_flux_robustesse import Bloque, attendre  # noqa: F401
from tests.test_sessions_lecture import inserer, lire_messages
from tests.test_sessions_questions import (  # noqa: F401  (fixtures et aides réutilisées)
    EMAIL_AUTRE,
    EMAIL_ETUDIANT,
    URL,
    analyser,
    banc,
    creer,
    envoyer,
    fabrique,
    messages,
    nb,
    profil_id,
    trames,
)

RACINE = Path(__file__).resolve().parents[1]
T0 = datetime.datetime(2020, 1, 1, 10, 0, tzinfo=datetime.timezone.utc)  # passé : les messages de l'application portent l'horloge réelle


def minute(n):
    return T0 + datetime.timedelta(minutes=n)


# --------------------------------------------------------------------------- aides


def echange(banc, statut="ok", contenu="R1", debut=0, question="Q1"):
    """Session de l'Étudiant avec une question `ok` et une réponse du statut demandé ; renvoie (session, question, réponse)."""
    sid = creer(banc)
    q = inserer(banc.dsn, sid, "utilisateur", question, "ok", minute(debut))
    r = inserer(banc.dsn, sid, "assistant", "" if statut == "retiree" else contenu, statut, minute(debut + 1))
    return sid, q, r


def regenerer(banc, sid, mid, entetes=None):
    return banc.client.post(f"{URL}/{sid}/messages/{mid}/regenerate", headers=entetes or banc.etudiant)


def evaluer(banc, sid, mid, valeur, entetes=None, corps=None):
    return banc.client.put(
        f"{URL}/{sid}/messages/{mid}/evaluation",
        json=corps if corps is not None else {"evaluation": valeur},
        headers=entetes or banc.etudiant,
    )


def ligne(dsn, mid):
    return lire(
        dsn,
        "SELECT role, statut, contenu, masquee, evaluation, remplace_message_id, message_utilisateur_id "
        "FROM messages WHERE id = %s",
        (mid,),
    )[0]


def evaluation_de(dsn, mid):
    return lire(dsn, "SELECT evaluation FROM messages WHERE id = %s", (mid,))[0][0]


def etat_base(dsn):
    return lire(
        dsn,
        "SELECT id, role, statut, contenu, masquee, evaluation, remplace_message_id FROM messages ORDER BY id",
    )


# --------------------------------------------------------------------------- régénération : nominal


def test_regeneration_cree_un_message_lie_et_masque_l_ancien_au_ok(banc):
    sid, q, ancien = echange(banc)
    envoi = envoyer(banc, sid)  # référence du contrat SSE (en-têtes, trames)
    assert envoi.status_code == 200
    nouvelle_question = [m for m in messages(banc.dsn, sid) if m[0] == "utilisateur"][-1][5]
    # Régénération de la dernière réponse (celle du second envoi).
    derniere = lire(banc.dsn, "SELECT id FROM messages WHERE role = 'assistant' ORDER BY cree_le DESC LIMIT 1")[0][0]
    avant = nb(banc.dsn, "messages")
    r = regenerer(banc, sid, derniere)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/event-stream")
    assert r.headers["cache-control"] == "no-cache" and r.headers["x-accel-buffering"] == "no"
    assert {k: envoi.headers[k] for k in ("cache-control", "x-accel-buffering")} == {
        k: r.headers[k] for k in ("cache-control", "x-accel-buffering")
    }
    assert [analyser(b)[0] for b in trames(r.text)] == [analyser(b)[0] for b in trames(envoi.text)] == ["jeton", "jeton", "fin"]
    assert nb(banc.dsn, "messages") == avant + 1  # un seul message : aucune nouvelle ligne de question
    nouvelle = lire(
        banc.dsn, "SELECT id FROM messages WHERE remplace_message_id = %s", (derniere,)
    )
    assert len(nouvelle) == 1
    role, statut, contenu, masquee, evaluation, remplace, question_liee = ligne(banc.dsn, nouvelle[0][0])
    assert (role, statut, contenu, masquee, evaluation) == ("assistant", "ok", "Bonjour monde", False, None)
    assert remplace == derniere and question_liee == nouvelle_question  # même question
    # L'ancienne réponse est masquée, jamais supprimée : texte et statut intacts.
    assert ligne(banc.dsn, derniere)[:4] == ("assistant", "ok", "Bonjour monde", True)
    assert ligne(banc.dsn, ancien)[3] is False  # la réponse d'un échange antérieur n'est pas touchée
    assert [m[0] for m in messages(banc.dsn, sid)].count("utilisateur") == 2


def test_get_messages_sans_masquees_avec_evaluation_et_lien(banc):
    sid, q, ancien = echange(banc, contenu="Ancienne")
    assert regenerer(banc, sid, ancien).status_code == 200
    items = lire_messages(banc, sid).json()["items"]
    assert [(m["role"], m["contenu"]) for m in items] == [("utilisateur", "Q1"), ("assistant", "Bonjour monde")]
    nouvelle = items[1]
    assert nouvelle["remplace_message_id"] == str(ancien) and nouvelle["evaluation"] is None and nouvelle["masquee"] is False
    assert items[0]["remplace_message_id"] is None and items[0]["evaluation"] is None
    assert all(m["id"] != str(ancien) for m in items)
    assert ligne(banc.dsn, ancien)[3] is True  # conservée en base


@pytest.mark.parametrize("statut", ["ok", "retiree", "interrompue", "erreur"])
def test_regeneration_autorisee_pour_les_quatre_statuts_finaux(banc, statut):
    sid, q, ancien = echange(banc, statut=statut, contenu="" if statut == "retiree" else "texte")
    r = regenerer(banc, sid, ancien)
    assert r.status_code == 200, r.text
    assert ligne(banc.dsn, ancien)[3] is True


# --------------------------------------------------------------------------- régénération : erreur et finalisations


def test_ancien_conserve_visible_si_le_nouveau_finit_en_erreur(banc):
    sid, q, ancien = echange(banc, contenu="Ancienne réponse")
    banc.pipeline.evenements = [EvenementSSE("jeton", {"texte": "début"})]
    banc.pipeline.panne = RuntimeError("panne")
    r = regenerer(banc, sid, ancien)
    assert r.status_code == 200
    assert [analyser(b)[0] for b in trames(r.text)] == ["jeton", "erreur"]
    assert ligne(banc.dsn, ancien)[3] is False  # toujours visible
    nouvelle = lire(banc.dsn, "SELECT id, statut FROM messages WHERE remplace_message_id = %s", (ancien,))
    assert [n[1] for n in nouvelle] == ["erreur"]
    items = lire_messages(banc, sid).json()["items"]
    assert [m["statut"] for m in items if m["role"] == "assistant"] == ["ok", "erreur"]


def test_regeneration_d_un_message_en_erreur_masque_toute_la_chaine(banc):
    sid, q, ancien = echange(banc, contenu="Ancienne réponse")
    banc.pipeline.evenements = []
    banc.pipeline.panne = RuntimeError("panne")
    assert regenerer(banc, sid, ancien).status_code == 200  # nouvelle réponse en `erreur`
    en_erreur = lire(banc.dsn, "SELECT id FROM messages WHERE remplace_message_id = %s", (ancien,))[0][0]
    banc.pipeline.evenements = [EvenementSSE("jeton", {"texte": "bon"}), EvenementSSE("fin", {})]
    banc.pipeline.panne = None
    assert regenerer(banc, sid, en_erreur).status_code == 200
    assert ligne(banc.dsn, ancien)[3] is True and ligne(banc.dsn, en_erreur)[3] is True
    visibles = [m for m in lire_messages(banc, sid).json()["items"] if m["role"] == "assistant"]
    assert [m["contenu"] for m in visibles] == ["bon"]


@pytest.mark.parametrize("statut", ["retiree", "interrompue"])
def test_ancien_masque_aussi_a_la_finalisation_retiree_ou_interrompue(banc, statut):
    sid, q, ancien = echange(banc)

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            async with pool.connection() as connexion:
                async with connexion.transaction():
                    nouvelle = await service.enregistrer_regeneration(
                        connexion, profil_id(banc.dsn, EMAIL_ETUDIANT), uuid.UUID(sid), ancien
                    )
            assert ligne(banc.dsn, ancien)[3] is False  # pas masqué avant la finalisation
            async with pool.connection() as connexion:
                async with connexion.transaction():
                    assert await service.finaliser_message(
                        connexion, profil_id(banc.dsn, EMAIL_ETUDIANT), nouvelle.message_assistant_id, statut, ""
                    )
            return nouvelle.message_assistant_id
        finally:
            await pool.close()

    nouveau = asyncio.run(scenario())
    assert ligne(banc.dsn, nouveau)[1] == statut and ligne(banc.dsn, ancien)[3] is True


def test_finalisation_erreur_ne_masque_pas_l_ancien(banc):
    sid, q, ancien = echange(banc)

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            proprietaire = profil_id(banc.dsn, EMAIL_ETUDIANT)
            async with pool.connection() as connexion:
                async with connexion.transaction():
                    nouvelle = await service.enregistrer_regeneration(connexion, proprietaire, uuid.UUID(sid), ancien)
            async with pool.connection() as connexion:
                async with connexion.transaction():
                    await service.finaliser_message(connexion, proprietaire, nouvelle.message_assistant_id, "erreur", "")
        finally:
            await pool.close()

    asyncio.run(scenario())
    assert ligne(banc.dsn, ancien)[3] is False


def test_invalider_resume_appele_dans_la_transaction_de_finalisation(banc, monkeypatch):
    appels = []

    async def espion(connexion, session_id, proprietaire_id, masques):
        appels.append((session_id, list(masques)))

    # Story 4.4 : le point d'appel de la finalisation est `invalider_si_absorbe` (le point d'accroche sans effet de la 3.12
    # est remplacé ; la décision « rang <= borne » est testée dans test_resume_contexte_invalidation.py).
    monkeypatch.setattr(service, "invalider_si_absorbe", espion)
    sid, q, ancien = echange(banc)
    assert regenerer(banc, sid, ancien).status_code == 200
    assert appels == [(uuid.UUID(sid), [ancien])]
    # Une réponse ordinaire (aucun message remplacé) ne l'appelle pas.
    envoyer(banc, sid)
    assert len(appels) == 1


def test_flux_regenere_coupe_finalise_interrompue_et_masque_l_ancien(banc):
    sid, q, ancien = echange(banc)
    proprietaire = profil_id(banc.dsn, EMAIL_ETUDIANT)

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            async with pool.connection() as connexion:
                async with connexion.transaction():
                    nouvelle = await service.enregistrer_regeneration(connexion, proprietaire, uuid.UUID(sid), ancien)
            demande = DemandeReponse(
                proprietaire, uuid.UUID(sid), nouvelle.message_utilisateur_id, nouvelle.message_assistant_id, "Q1"
            )
            flux = chat_service.FluxReponse(pool, Bloque(), demande, 10, 30)
            assert (await flux.trames.__anext__()).startswith("event: jeton")
            await flux.trames.aclose()  # GeneratorExit : finalisation `interrompue` conservée
            return nouvelle.message_assistant_id
        finally:
            await pool.close()

    nouveau = asyncio.run(scenario())
    assert ligne(banc.dsn, nouveau)[1:3] == ("interrompue", "partiel")
    assert ligne(banc.dsn, ancien)[3] is True


def test_balayage_des_orphelins_ne_masque_pas_l_ancien_d_une_regeneration_reclassee(banc):
    # Story 3.13 : le balayage reclasse en `erreur` (et non plus `interrompue`) ; un message `erreur` ne masque rien.
    sid, q, ancien = echange(banc)
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        orpheline = c.execute(
            "INSERT INTO messages (session_id, role, statut, message_utilisateur_id, remplace_message_id) "
            "VALUES (%s, 'assistant', 'en_generation', %s, %s) RETURNING id",
            (sid, q, ancien),
        ).fetchone()[0]

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            return await service.reclasser_generations_orphelines(pool, 0)
        finally:
            await pool.close()

    assert asyncio.run(scenario()) == 1
    assert ligne(banc.dsn, orpheline)[1] == "erreur" and ligne(banc.dsn, ancien)[3] is False


# --------------------------------------------------------------------------- régénération : conditions et concurrence


def test_dernier_message_seulement(banc):
    sid = creer(banc)
    q1 = inserer(banc.dsn, sid, "utilisateur", "Q1", "ok", minute(0))
    r1 = inserer(banc.dsn, sid, "assistant", "R1", "ok", minute(1))
    q2 = inserer(banc.dsn, sid, "utilisateur", "Q2", "ok", minute(2))
    r2 = inserer(banc.dsn, sid, "assistant", "R2", "ok", minute(3))
    avant = etat_base(banc.dsn)
    for cible in (r1, q1, q2):  # réponse non finale, questions
        r = regenerer(banc, sid, cible)
        assert r.status_code == 409 and r.json()["code"] == "REGENERATION_IMPOSSIBLE", r.text
    assert etat_base(banc.dsn) == avant and banc.pipeline.appels == [] and banc.pipeline.appels_reecriture == []
    assert regenerer(banc, sid, r2).status_code == 200
    # L'ancienne réponse masquée n'est plus la dernière : elle ne se régénère plus.
    assert regenerer(banc, sid, r2).status_code == 409


def test_message_en_generation_et_regeneration_en_cours_refuses(banc):
    sid, q, ancien = echange(banc)
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        en_cours = c.execute(
            "INSERT INTO messages (session_id, role, statut, message_utilisateur_id, remplace_message_id) "
            "VALUES (%s, 'assistant', 'en_generation', %s, %s) RETURNING id",
            (sid, q, ancien),
        ).fetchone()[0]
    avant = etat_base(banc.dsn)
    for cible in (ancien, en_cours):  # déjà remplacée par un message `en_generation` ; message en génération
        r = regenerer(banc, sid, cible)
        assert r.status_code == 409 and r.json()["code"] == "REGENERATION_IMPOSSIBLE"
    assert etat_base(banc.dsn) == avant


def test_double_regeneration_simultanee_un_seul_message_grace_au_verrou(banc):
    """Prouve le verrou de Session : une connexion tient `SELECT … FOR UPDATE` sur la Session ; deux appels concurrents à
    `enregistrer_regeneration` ATTENDENT ; une fois le verrou relâché, un seul crée le message et l'autre reçoit 409.
    Sans le verrou (lecture sans `FOR UPDATE`), les deux appels ne seraient pas bloqués (`done()` vrai avant la libération)
    et créeraient chacun un message : ce test échouerait."""
    sid, q, ancien = echange(banc)
    proprietaire = profil_id(banc.dsn, EMAIL_ETUDIANT)

    async def appel(pool):
        async with pool.connection() as connexion:
            async with connexion.transaction():
                return await service.enregistrer_regeneration(connexion, proprietaire, uuid.UUID(sid), ancien)

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            async with pool.connection() as detenteur:
                async with detenteur.transaction():
                    await detenteur.execute("SELECT 1 FROM sessions WHERE id = %s FOR UPDATE", (sid,))
                    taches = [asyncio.create_task(appel(pool)) for _ in range(2)]
                    await asyncio.sleep(0.5)
                    assert not any(t.done() for t in taches)  # bloquées par le verrou
                # verrou relâché (validation de la transaction du détenteur)
            return await asyncio.gather(*taches, return_exceptions=True)
        finally:
            await pool.close()

    resultats = asyncio.run(scenario())
    reussis = [r for r in resultats if isinstance(r, service.RegenerationEnregistree)]
    refuses = [r for r in resultats if isinstance(r, ErreurApplicative)]
    assert len(reussis) == 1 and len(refuses) == 1 and refuses[0].code == "REGENERATION_IMPOSSIBLE"
    assert lire(banc.dsn, "SELECT count(*) FROM messages WHERE remplace_message_id = %s", (ancien,))[0][0] == 1
    assert nb(banc.dsn, "messages") == 3


def test_double_regeneration_simultanee_via_http(banc):
    sid, q, ancien = echange(banc)
    banc.pipeline.delai = 0.05
    with ThreadPoolExecutor(max_workers=2) as pool:
        resultats = [f.result() for f in [pool.submit(regenerer, banc, sid, ancien) for _ in range(2)]]
    assert sorted(r.status_code for r in resultats) == [200, 409]
    assert nb(banc.dsn, "messages") == 3


def test_cree_le_est_pris_a_l_horloge_reelle_pas_a_celle_de_la_transaction(base_migree):
    """`messages.cree_le` vaut `clock_timestamp()` : l'ordre d'affichage suit l'ordre réel des insertions, même dans une
    transaction (une régénération ou une question n'est jamais datée avant un message déjà écrit)."""
    dsn, _ = base_migree
    defaut = lire(
        dsn,
        "SELECT column_default FROM information_schema.columns WHERE table_name = 'messages' AND column_name = 'cree_le'",
    )[0][0]
    assert "clock_timestamp" in defaut
    with psycopg.connect(dsn) as c:  # une seule transaction
        profil = uuid.uuid4()
        c.execute("INSERT INTO profils (id, email) VALUES (%s, 'h@example.com')", (profil,))
        session = c.execute("INSERT INTO sessions (proprietaire_id) VALUES (%s) RETURNING id", (profil,)).fetchone()[0]
        question = c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) "
            "VALUES (%s, 'utilisateur', 'q', 'ok', %s) RETURNING id",
            (session, uuid.uuid4()),
        ).fetchone()[0]
        premiere = assistant(c, session, question, "ok")
        seconde = assistant(c, session, question, "ok", remplace=premiere)
        dates = [c.execute("SELECT cree_le FROM messages WHERE id = %s", (i,)).fetchone()[0] for i in (question, premiere, seconde)]
    assert dates[0] < dates[1] < dates[2]


def test_masquage_refuse_par_la_base_ne_reecrit_pas_la_reponse_sans_sources(banc, monkeypatch):
    """Un refus du masquage (trigger) n'est PAS une erreur de données de Sources : aucun repli « réponse sans source »."""
    sid, q, ancien = echange(banc)
    recus = []
    reel = service.finaliser_message

    async def espion(*args, **kwargs):
        recus.append(args[9])  # sources_web de chaque essai de finalisation
        return await reel(*args, **kwargs)

    async def refus(*args, **kwargs):
        raise psycopg.errors.IntegrityConstraintViolation("masquage refusé")

    monkeypatch.setattr(service, "finaliser_message", espion)
    monkeypatch.setattr(service.repository, "masquer_reponses_remplacees", refus)
    web = SourceWebProduite(1, "Titre", "https://exemple.fr/page", "exemple.fr", "Extrait")
    banc.pipeline.evenements = [
        EvenementSSE("jeton", {"texte": "Texte [1]"}),
        EvenementSSE("citations", {}, ProductionSources("Texte [1]", (), (web,))),
        EvenementSSE("fin", {"decision": "web", "issue": "ok"}),
    ]
    r = regenerer(banc, sid, ancien)
    assert r.status_code == 200
    assert [analyser(b)[0] for b in trames(r.text)][-1] == "erreur"
    assert len(recus) == 2 and all(len(s) == 1 for s in recus)  # jamais d'essai sans sources
    nouvelle = lire(banc.dsn, "SELECT statut, contenu FROM messages WHERE remplace_message_id = %s", (ancien,))
    assert nouvelle == [("en_generation", "")]  # rien d'écrit : transaction annulée
    assert ligne(banc.dsn, ancien)[3] is False
    assert nb(banc.dsn, "sources_citees") == 0


def test_contexte_arrete_a_la_question_regeneree_sans_la_reponse_remplacee(banc):
    sid = creer(banc)
    inserer(banc.dsn, sid, "utilisateur", "Q1", "ok", minute(0))
    inserer(banc.dsn, sid, "assistant", "R1", "ok", minute(1))
    q2 = inserer(banc.dsn, sid, "utilisateur", "Q2", "ok", minute(2))
    r2 = inserer(banc.dsn, sid, "assistant", "R2 ancienne", "ok", minute(3))
    assert regenerer(banc, sid, r2).status_code == 200
    (question, contexte), = banc.pipeline.appels_reecriture
    assert question == "Q2"  # la même question, relue en base
    assert [(m.role, m.contenu) for m in contexte.messages] == [("utilisateur", "Q1"), ("assistant", "R1")]
    demande = banc.pipeline.appels[-1]
    assert demande.question == "Q2" and demande.message_utilisateur_id == q2
    assert demande.contexte == contexte
    assert demande.question_autonome == "Question autonome simulée."  # réécriture refaite
    # Une question suivante ne voit plus la réponse masquée.
    assert envoyer(banc, sid, "Q3").status_code == 200
    contexte3 = banc.pipeline.appels_reecriture[-1][1]
    assert [m.contenu for m in contexte3.messages] == ["Q1", "R1", "Q2", "Bonjour monde"]


def test_regeneration_de_la_premiere_reponse_sans_contexte_question_autonome_ignoree(banc):
    # Adapté (story 5.1) : la classification est systématique, même sans contexte ; sa réécriture est alors ignorée.
    sid, q, ancien = echange(banc)
    assert regenerer(banc, sid, ancien).status_code == 200
    assert len(banc.pipeline.appels_reecriture) == 1
    demande = banc.pipeline.appels[-1]
    assert demande.contexte.messages == () and demande.question_autonome is None and demande.question == "Q1"


def test_reecriture_en_echec_503_sans_rien_ecrire(banc):
    sid = creer(banc)
    inserer(banc.dsn, sid, "utilisateur", "Q1", "ok", minute(0))
    inserer(banc.dsn, sid, "assistant", "R1", "ok", minute(1))
    inserer(banc.dsn, sid, "utilisateur", "Q2", "ok", minute(2))
    r2 = inserer(banc.dsn, sid, "assistant", "R2", "ok", minute(3))
    avant = etat_base(banc.dsn)
    maj = lire(banc.dsn, "SELECT maj_le FROM sessions WHERE id = %s", (sid,))
    vus = []
    banc.pipeline.avant_reecriture = lambda: vus.append(nb(banc.dsn, "messages"))  # base observée AVANT l'appel
    banc.pipeline.panne_reecriture = LLMIndisponible("hors service")
    r = regenerer(banc, sid, r2)
    assert r.status_code == 503 and r.json()["code"] == "FOURNISSEUR_IA_INDISPONIBLE"
    assert vus == [4] and banc.pipeline.appels == []
    assert etat_base(banc.dsn) == avant and lire(banc.dsn, "SELECT maj_le FROM sessions WHERE id = %s", (sid,)) == maj


def test_regeneration_ne_compte_pas_comme_question(banc):
    sid, q, ancien = echange(banc)
    maj = lire(banc.dsn, "SELECT maj_le FROM sessions WHERE id = %s", (sid,))[0][0]
    assert regenerer(banc, sid, ancien).status_code == 200
    assert lire(banc.dsn, "SELECT maj_le FROM sessions WHERE id = %s", (sid,))[0][0] > maj  # `maj_le` avance
    # Aucune ligne de question ajoutée ; le titre de la Session n'est pas touché.
    assert lire(banc.dsn, "SELECT count(*) FROM messages WHERE role = 'utilisateur'")[0][0] == 1
    assert lire(banc.dsn, "SELECT titre FROM sessions WHERE id = %s", (sid,))[0][0] is None



def test_chaine_a_b_c_ok_masque_a_et_b(banc):
    sid, q, a = echange(banc, contenu="A")
    assert regenerer(banc, sid, a).status_code == 200
    b = lire(banc.dsn, "SELECT id FROM messages WHERE remplace_message_id = %s", (a,))[0][0]
    assert regenerer(banc, sid, b).status_code == 200
    c = lire(banc.dsn, "SELECT id FROM messages WHERE remplace_message_id = %s", (b,))[0][0]
    assert (ligne(banc.dsn, a)[3], ligne(banc.dsn, b)[3], ligne(banc.dsn, c)[3]) == (True, True, False)
    assert [m["id"] for m in lire_messages(banc, sid).json()["items"] if m["role"] == "assistant"] == [str(c)]


def test_chaine_a_ok_b_erreur_c_erreur_toutes_visibles(banc):
    """Comportement documenté : tant qu'aucune régénération n'aboutit, A, B et C restent visibles (le frontend 3.12b
    n'affiche que la dernière réponse réussie et l'erreur la plus récente)."""
    sid, q, a = echange(banc, contenu="A")
    banc.pipeline.evenements = []
    banc.pipeline.panne = RuntimeError("panne")
    assert regenerer(banc, sid, a).status_code == 200
    b = lire(banc.dsn, "SELECT id FROM messages WHERE remplace_message_id = %s", (a,))[0][0]
    assert regenerer(banc, sid, b).status_code == 200  # B (erreur) est la dernière : régénérable
    c = lire(banc.dsn, "SELECT id FROM messages WHERE remplace_message_id = %s", (b,))[0][0]
    assert [ligne(banc.dsn, i)[1] for i in (a, b, c)] == ["ok", "erreur", "erreur"]
    assert not any(ligne(banc.dsn, i)[3] for i in (a, b, c))
    visibles = [m["id"] for m in lire_messages(banc, sid).json()["items"] if m["role"] == "assistant"]
    assert visibles == [str(a), str(b), str(c)]


def test_regenerer_apres_le_balayage_d_une_reponse_orpheline(banc):
    sid, q, a = echange(banc, contenu="A")
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        orpheline = c.execute(
            "INSERT INTO messages (session_id, role, statut, message_utilisateur_id, remplace_message_id) "
            "VALUES (%s, 'assistant', 'en_generation', %s, %s) RETURNING id",
            (sid, q, a),
        ).fetchone()[0]

    async def balayer():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            return await service.reclasser_generations_orphelines(pool, 0)
        finally:
            await pool.close()

    assert asyncio.run(balayer()) == 1
    # Story 3.13 : reclassée `erreur`, l'orpheline ne masque pas A ; A n'est plus la dernière réponse (409).
    assert regenerer(banc, sid, a).status_code == 409
    assert regenerer(banc, sid, orpheline).status_code == 200  # la réponse reclassée `erreur` se régénère
    nouvelle = lire(banc.dsn, "SELECT id FROM messages WHERE remplace_message_id = %s", (orpheline,))[0][0]
    assert [ligne(banc.dsn, i)[3] for i in (a, orpheline, nouvelle)] == [True, True, False]  # masqués à la finalisation de la nouvelle


def test_balayage_n_appelle_plus_le_point_d_accroche_du_resume(banc, monkeypatch):
    # Story 3.13 : le balayage reclasse en `erreur`, donc ne masque rien (aucun appel à `invalider_resume`).
    appels = []

    async def espion(connexion, session_id, proprietaire_id, masques):
        appels.append((session_id, list(masques)))

    monkeypatch.setattr(service, "invalider_si_absorbe", espion)
    sid, q, ancien = echange(banc)
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute(
            "INSERT INTO messages (session_id, role, statut, message_utilisateur_id, remplace_message_id) "
            "VALUES (%s, 'assistant', 'en_generation', %s, %s)",
            (sid, q, ancien),
        )

    async def balayer():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            return await service.reclasser_generations_orphelines(pool, 0)
        finally:
            await pool.close()

    assert asyncio.run(balayer()) == 1
    assert appels == []


# --------------------------------------------------------------------------- IDOR


def test_idor_regenerate(banc):
    sid, q, ancien = echange(banc)
    autre_sid, autre_q, autre_r = echange(banc, contenu="R autre")
    avant = etat_base(banc.dsn)
    corps = []
    # Session d'autrui, inconnue ou mal formée : SESSION_INTROUVABLE, quel que soit le message.
    for identifiant in (sid, uuid.uuid4(), "pas-un-uuid"):
        r = regenerer(banc, identifiant, ancien, entetes=banc.autre)
        assert r.status_code == 404 and r.json()["code"] == "SESSION_INTROUVABLE", r.text
        corps.append({k: v for k, v in r.json().items() if k != "request_id"})
    assert all(c == corps[0] for c in corps)
    # Message d'une autre Session de l'appelant, inconnu ou mal formé : MESSAGE_INTROUVABLE.
    for identifiant in (autre_r, uuid.uuid4(), "pas-un-uuid"):
        r = regenerer(banc, sid, identifiant)
        assert r.status_code == 404 and r.json()["code"] == "MESSAGE_INTROUVABLE", r.text
    # Authentification : sans jeton 401, Administrateur 403.
    assert banc.client.post(f"{URL}/{sid}/messages/{ancien}/regenerate").status_code == 401
    assert regenerer(banc, sid, ancien, entetes=banc.admin).status_code == 403
    assert etat_base(banc.dsn) == avant and banc.pipeline.appels == []


def test_idor_evaluation(banc):
    sid, q, ancien = echange(banc)
    autre_sid, autre_q, autre_r = echange(banc, contenu="R autre")
    avant = etat_base(banc.dsn)
    for identifiant in (sid, uuid.uuid4(), "pas-un-uuid"):
        r = evaluer(banc, identifiant, ancien, "positive", entetes=banc.autre)
        assert r.status_code == 404 and r.json()["code"] == "SESSION_INTROUVABLE", r.text
    for identifiant in (autre_r, uuid.uuid4(), "pas-un-uuid"):
        r = evaluer(banc, sid, identifiant, "positive")
        assert r.status_code == 404 and r.json()["code"] == "MESSAGE_INTROUVABLE", r.text
    assert banc.client.put(f"{URL}/{sid}/messages/{ancien}/evaluation", json={"evaluation": None}).status_code == 401
    assert evaluer(banc, sid, ancien, "positive", entetes=banc.admin).status_code == 403
    assert etat_base(banc.dsn) == avant


def test_evaluation_lisible_seulement_par_le_proprietaire(banc):
    sid, q, ancien = echange(banc)
    assert evaluer(banc, sid, ancien, "negative").status_code == 200
    r = lire_messages(banc, sid, banc.autre)
    assert r.status_code == 404 and "negative" not in r.text
    assert lire_messages(banc, sid, banc.admin).status_code == 403
    assert [m["evaluation"] for m in lire_messages(banc, sid).json()["items"]] == [None, "negative"]


# --------------------------------------------------------------------------- évaluation


def test_evaluation_valeurs_bascule_et_idempotence(banc):
    sid, q, ancien = echange(banc)
    for valeur in ("positive", "positive", "negative", None, None, "positive"):  # répétition = même résultat
        r = evaluer(banc, sid, ancien, valeur)
        assert r.status_code == 200, r.text
        assert r.json() == {"id": str(ancien), "evaluation": valeur}
        assert evaluation_de(banc.dsn, ancien) == valeur
    items = lire_messages(banc, sid).json()["items"]
    assert items[1]["evaluation"] == "positive" and items[0]["evaluation"] is None


def test_evaluation_seulement_pour_une_reponse_ok(banc):
    sid, q, ancien = echange(banc, statut="ok")
    assert evaluer(banc, sid, ancien, "negative").status_code == 200
    assert evaluation_de(banc.dsn, ancien) == "negative"
    for statut in ("retiree", "interrompue", "erreur"):  # pas de pouces (story 3.13 : réponse interrompue)
        sid2, q2, autre = echange(banc, statut=statut)
        r = evaluer(banc, sid2, autre, "positive")
        assert r.status_code == 409 and r.json()["code"] == "REGENERATION_IMPOSSIBLE", (statut, r.text)
        assert evaluation_de(banc.dsn, autre) is None


def test_get_messages_ne_renvoie_l_evaluation_que_pour_ok(banc):
    sid, q, ancien = echange(banc, statut="interrompue")
    with psycopg.connect(banc.dsn, autocommit=True) as c:  # évaluation posée hors API (donnée héritée)
        c.execute("UPDATE messages SET evaluation = 'positive' WHERE id = %s", (ancien,))
    assert lire_messages(banc, sid).json()["items"][1]["evaluation"] is None
    sid2, q2, ok = echange(banc)
    assert evaluer(banc, sid2, ok, "positive").status_code == 200
    assert lire_messages(banc, sid2).json()["items"][1]["evaluation"] == "positive"


@pytest.mark.parametrize(
    "corps",
    [
        {"evaluation": "excellent"},
        {"evaluation": ""},
        {"evaluation": "POSITIVE"},
        {"evaluation": 1},
        {"evaluation": True},
        {},
        {"evaluation": "positive", "autre": 1},
        [],
    ],
)
def test_evaluation_hors_enumeration_422(banc, corps):
    sid, q, ancien = echange(banc)
    r = evaluer(banc, sid, ancien, None, corps=corps)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE", r.text
    assert evaluation_de(banc.dsn, ancien) is None


def test_evaluation_message_utilisateur_en_generation_et_masque(banc):
    sid, q, ancien = echange(banc)
    r = evaluer(banc, sid, q, "positive")
    assert r.status_code == 404 and r.json()["code"] == "MESSAGE_INTROUVABLE"
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        en_cours = c.execute(
            "INSERT INTO messages (session_id, role, statut, message_utilisateur_id) "
            "VALUES (%s, 'assistant', 'en_generation', %s) RETURNING id",
            (sid, q),
        ).fetchone()[0]
    r = evaluer(banc, sid, en_cours, "positive")
    assert r.status_code == 409 and r.json()["code"] == "REGENERATION_IMPOSSIBLE"
    assert evaluation_de(banc.dsn, en_cours) is None
    # Réponse masquée (remplacée) : non modifiable, évaluation figée (409 REGENERATION_IMPOSSIBLE, choix documenté).
    sid2, q2, ancien2 = echange(banc, contenu="R2")
    assert evaluer(banc, sid2, ancien2, "positive").status_code == 200
    assert regenerer(banc, sid2, ancien2).status_code == 200
    for valeur in ("negative", None, "positive"):
        r = evaluer(banc, sid2, ancien2, valeur)
        assert r.status_code == 409 and r.json()["code"] == "REGENERATION_IMPOSSIBLE", r.text
    assert evaluation_de(banc.dsn, ancien2) == "positive"
    nouvelle = lire(banc.dsn, "SELECT id FROM messages WHERE remplace_message_id = %s", (ancien2,))[0][0]
    assert evaluation_de(banc.dsn, nouvelle) is None  # actions remises à zéro pour la nouvelle réponse
    assert evaluer(banc, sid2, nouvelle, "negative").status_code == 200


def test_evaluation_isolation_entre_utilisateurs(banc):
    sid, q, ancien = echange(banc)
    autre = creer(banc, banc.autre)
    inserer(banc.dsn, autre, "utilisateur", "QA", "ok", minute(0))
    reponse_autre = inserer(banc.dsn, autre, "assistant", "RA", "ok", minute(1))
    assert evaluer(banc, sid, ancien, "positive").status_code == 200
    assert evaluer(banc, autre, reponse_autre, "negative", entetes=banc.autre).status_code == 200
    assert evaluation_de(banc.dsn, ancien) == "positive" and evaluation_de(banc.dsn, reponse_autre) == "negative"
    # Le message de l'autre, par l'identifiant de SA Session ou de la mienne : refusé.
    assert evaluer(banc, autre, reponse_autre, None).status_code == 404
    assert evaluer(banc, sid, reponse_autre, None).status_code == 404
    assert evaluation_de(banc.dsn, reponse_autre) == "negative"


def test_aucune_route_d_administration_ne_renvoie_l_evaluation():
    from app.openapi_export import construire_schema

    schema = construire_schema()
    for chemin, operations in schema["paths"].items():
        if "/admin" in chemin:
            assert "evaluation" not in json.dumps(operations)
    assert "evaluation" in schema["components"]["schemas"]["MessageReponse"]["properties"]
    assert set(schema["paths"]["/api/v1/sessions/{session_id}/messages/{message_id}/evaluation"]) == {"put"}
    assert set(schema["paths"]["/api/v1/sessions/{session_id}/messages/{message_id}/regenerate"]) == {"post"}


# --------------------------------------------------------------------------- migration 0015 : colonnes, CHECK, trigger, droits


def test_migration_0015_colonnes_defauts_et_droits(base_migree):
    dsn, dsn_app = base_migree
    assert ("0015",) in lire(dsn, "SELECT version FROM schema_migrations ORDER BY 1")
    colonnes = {
        c[0]: c[1:]
        for c in lire(
            dsn,
            "SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
            "WHERE table_name = 'messages' AND column_name IN ('remplace_message_id', 'masquee', 'evaluation')",
        )
    }
    assert colonnes["remplace_message_id"] == ("uuid", "YES", None)
    assert colonnes["masquee"] == ("boolean", "NO", "false")
    assert colonnes["evaluation"] == ("text", "YES", None)
    droits = dict(
        lire(
            dsn,
            "SELECT c, has_column_privilege('ragsco_app', 'messages', c, 'UPDATE') "
            "FROM unnest(ARRAY['masquee', 'evaluation', 'remplace_message_id', 'contenu', 'statut', 'role', 'session_id']) c",
        )
    )
    assert droits == {
        "masquee": True, "evaluation": True, "remplace_message_id": False,
        "contenu": True, "statut": True, "role": False, "session_id": False,
    }
    with psycopg.connect(dsn_app, autocommit=True) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE messages SET remplace_message_id = NULL")
    # La clé étrangère est `ON DELETE SET NULL`.
    assert lire(
        dsn,
        "SELECT confdeltype FROM pg_constraint WHERE conrelid = 'messages'::regclass AND contype = 'f' "
        "AND conkey = ARRAY[(SELECT attnum FROM pg_attribute WHERE attrelid = 'messages'::regclass "
        "AND attname = 'remplace_message_id')]",
    ) == [("n",)]


def preparer(c):
    """Profil, Session, question `ok` et réponse `ok` (superutilisateur) ; renvoie (session, question, réponse)."""
    profil = uuid.uuid4()
    c.execute("INSERT INTO profils (id, email) VALUES (%s, %s)", (profil, f"{profil}@example.com"))
    session = c.execute("INSERT INTO sessions (proprietaire_id) VALUES (%s) RETURNING id", (profil,)).fetchone()[0]
    question = c.execute(
        "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) "
        "VALUES (%s, 'utilisateur', 'q', 'ok', %s) RETURNING id",
        (session, uuid.uuid4()),
    ).fetchone()[0]
    return session, question, assistant(c, session, question, "ok")


def assistant(c, session, question, statut, remplace=None, contenu="r"):
    return c.execute(
        "INSERT INTO messages (session_id, role, contenu, statut, message_utilisateur_id, remplace_message_id) "
        "VALUES (%s, 'assistant', %s, %s, %s, %s) RETURNING id",
        (session, contenu, statut, question, remplace),
    ).fetchone()[0]


def test_migration_0015_check(base_migree):
    dsn, _ = base_migree
    with psycopg.connect(dsn, autocommit=True) as c:
        session, question, ok = preparer(c)
        with pytest.raises(psycopg.errors.CheckViolation):  # hors énumération
            c.execute("UPDATE messages SET evaluation = 'neutre' WHERE id = %s", (ok,))
        # remplace_message_id seulement pour un assistant ; evaluation et masquee seulement pour un assistant.
        for colonnes, valeurs in (
            ("remplace_message_id", (ok,)),
            ("evaluation", ("positive",)),
            ("masquee", (True,)),
        ):
            with pytest.raises(psycopg.errors.CheckViolation):
                c.execute(
                    f"INSERT INTO messages (session_id, role, statut, client_message_id, {colonnes}) "
                    "VALUES (%s, 'utilisateur', 'ok', %s, %s)",
                    (session, uuid.uuid4(), *valeurs),
                )
        # Une réponse en génération n'est ni évaluée ni masquée ; une réponse ne se remplace pas elle-même.
        for colonnes, valeurs in (("evaluation", "'positive'"), ("masquee", "true")):
            with pytest.raises(psycopg.errors.CheckViolation):
                c.execute(
                    f"INSERT INTO messages (session_id, role, statut, message_utilisateur_id, {colonnes}) "
                    f"VALUES (%s, 'assistant', 'en_generation', %s, {valeurs})",
                    (session, question),
                )
        propre = uuid.uuid4()
        with pytest.raises(psycopg.errors.CheckViolation):
            c.execute(
                "INSERT INTO messages (id, session_id, role, statut, message_utilisateur_id, remplace_message_id) "
                "VALUES (%s, %s, 'assistant', 'ok', %s, %s)",
                (propre, session, question, propre),
            )
        # Valeurs valides.
        for valeur in ("positive", "negative", None):
            c.execute("UPDATE messages SET evaluation = %s WHERE id = %s", (valeur, ok))
        assert c.execute("SELECT masquee, evaluation FROM messages WHERE id = %s", (question,)).fetchone() == (False, None)


def test_migration_0015_trigger_evaluation_masquage_et_interdits(base_migree):
    dsn, _ = base_migree
    with psycopg.connect(dsn, autocommit=True) as c:
        session, question, ancien = preparer(c)
        interdit = psycopg.errors.IntegrityConstraintViolation
        # Évaluation d'une réponse finalisée : permise ; d'une réponse en génération, d'une question : interdite.
        c.execute("UPDATE messages SET evaluation = 'positive' WHERE id = %s", (ancien,))
        en_generation = assistant(c, session, question, "en_generation")
        for cible in (en_generation, question):
            with pytest.raises(interdit):
                c.execute("UPDATE messages SET evaluation = 'positive' WHERE id = %s", (cible,))
        # Finalisation : jamais d'évaluation ni de masquage à cette occasion.
        for affectation in ("evaluation = 'positive'", "masquee = true"):
            with pytest.raises(interdit):
                c.execute(f"UPDATE messages SET statut = 'ok', {affectation} WHERE id = %s", (en_generation,))
        # Toute autre modification d'une réponse finalisée ou d'une question reste interdite.
        for affectation, cible in (
            ("contenu = 'autre'", ancien),
            ("statut = 'erreur'", ancien),
            ("decision = 'cours', issue = 'ok'", ancien),
            ("web_non_consulte = true", ancien),
            (f"remplace_message_id = '{question}'", ancien),
            ("contenu = 'autre'", question),
            ("masquee = true", question),
        ):
            with pytest.raises(interdit):
                c.execute(f"UPDATE messages SET {affectation} WHERE id = %s", (cible,))
        # Masquage sans réponse de remplacement finalisée : interdit (aucune, en génération, en erreur).
        with pytest.raises(interdit):
            c.execute("UPDATE messages SET masquee = true WHERE id = %s", (ancien,))
        remplacante = assistant(c, session, question, "en_generation", remplace=ancien)
        with pytest.raises(interdit):
            c.execute("UPDATE messages SET masquee = true WHERE id = %s", (ancien,))
        c.execute("UPDATE messages SET statut = 'erreur' WHERE id = %s", (remplacante,))
        with pytest.raises(interdit):
            c.execute("UPDATE messages SET masquee = true WHERE id = %s", (ancien,))
        # Réponse de remplacement finalisée : masquage permis, mais ni dé-masquage ni évaluation d'une réponse masquée.
        for statut in ("ok", "retiree", "interrompue"):
            session2, question2, vieux = preparer(c)
            nouveau = assistant(c, session2, question2, "en_generation", remplace=vieux)
            c.execute("UPDATE messages SET statut = %s, contenu = '' WHERE id = %s", (statut, nouveau))
            c.execute("UPDATE messages SET masquee = true WHERE id = %s", (vieux,))
            assert c.execute("SELECT masquee FROM messages WHERE id = %s", (vieux,)).fetchone()[0] is True
        for affectation in ("masquee = false", "evaluation = 'negative'", "contenu = 'x'"):
            with pytest.raises(interdit):
                c.execute(f"UPDATE messages SET {affectation} WHERE id = %s", (vieux,))
        # Masquage et évaluation dans la même instruction : interdit.
        session3, question3, vieux3 = preparer(c)
        nouveau3 = assistant(c, session3, question3, "en_generation", remplace=vieux3)
        c.execute("UPDATE messages SET statut = 'ok' WHERE id = %s", (nouveau3,))
        with pytest.raises(interdit):
            c.execute("UPDATE messages SET masquee = true, evaluation = 'positive' WHERE id = %s", (vieux3,))
        # Une réponse d'une AUTRE question ne justifie pas le masquage.
        session4, question4, vieux4 = preparer(c)
        autre_question = c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) "
            "VALUES (%s, 'utilisateur', 'q2', 'ok', %s) RETURNING id",
            (session4, uuid.uuid4()),
        ).fetchone()[0]
        assistant(c, session4, autre_question, "ok", remplace=vieux4)
        with pytest.raises(interdit):
            c.execute("UPDATE messages SET masquee = true WHERE id = %s", (vieux4,))


def test_migration_0015_suppression_de_la_remplacee_met_le_lien_a_null(base_migree):
    dsn, _ = base_migree
    with psycopg.connect(dsn, autocommit=True) as c:
        session, question, ancien = preparer(c)
        nouveau = assistant(c, session, question, "ok", remplace=ancien)
        c.execute("DELETE FROM messages WHERE id = %s", (ancien,))
        assert c.execute("SELECT remplace_message_id FROM messages WHERE id = %s", (nouveau,)).fetchone()[0] is None
        # Suppression de la question : cascade sur les réponses (le lien ne bloque rien) ; de la Session : idem.
        autre_session, autre_question, vieux = preparer(c)
        autre_nouveau = assistant(c, autre_session, autre_question, "ok", remplace=vieux)
        c.execute("DELETE FROM messages WHERE id = %s", (autre_question,))
        assert c.execute("SELECT count(*) FROM messages WHERE id IN (%s, %s)", (vieux, autre_nouveau)).fetchone()[0] == 0
        troisieme, q3, a3 = preparer(c)
        assistant(c, troisieme, q3, "ok", remplace=a3)
        c.execute("DELETE FROM sessions WHERE id = %s", (troisieme,))
        assert c.execute("SELECT count(*) FROM messages WHERE session_id = %s", (troisieme,)).fetchone()[0] == 0


def test_migration_0015_sur_base_a_0014_avec_donnees_preexistantes(base_vierge):
    with tempfile.TemporaryDirectory() as dossier:
        for fichier in sorted((RACINE / "migrations").glob("*.sql")):
            if fichier.name < "0015":
                shutil.copy(fichier, dossier)
        assert appliquer_migrations(base_vierge, Path(dossier))[-1] == "0014_complement_web.sql"
    with psycopg.connect(base_vierge, autocommit=True) as c:  # base à 0014 : sans les colonnes de la 0015
        profil = uuid.uuid4()
        c.execute("INSERT INTO profils (id, email) VALUES (%s, 'a@example.com')", (profil,))
        session = c.execute("INSERT INTO sessions (proprietaire_id) VALUES (%s) RETURNING id", (profil,)).fetchone()[0]
        question = c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) "
            "VALUES (%s, 'utilisateur', 'q', 'ok', %s) RETURNING id",
            (session, uuid.uuid4()),
        ).fetchone()[0]
        reponse = c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, message_utilisateur_id) "
            "VALUES (%s, 'assistant', 'r', 'ok', %s) RETURNING id",
            (session, question),
        ).fetchone()[0]
    assert [n[:4] for n in appliquer_migrations(base_vierge)] == ["0015", "0016", "0017", "0018", "0019", "0020", "0021", "0022", "0023", "0024", "0025", "0026", "0027", "0028", "0029"]
    with psycopg.connect(base_vierge, autocommit=True) as c:
        assert c.execute(
            "SELECT masquee, evaluation, remplace_message_id FROM messages WHERE id = %s", (reponse,)
        ).fetchone() == (False, None, None)
