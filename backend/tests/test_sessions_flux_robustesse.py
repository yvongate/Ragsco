"""Story 3.1 (backend), robustesse du flux : coupure du client, finalisation, délais, balayage, bornes du corps.

Même banc que `test_sessions_questions.py` (faux pipeline, vraie base Postgres, rôle applicatif `ragsco_app`).
"""

import asyncio
import json
import logging
import uuid

import psycopg
import pytest

from app.core.deps import creer_pool
from app.main import creer_application
from app.modules.chat import service as chat_service
from app.modules.sessions import service
from app.core.jeton import VerificateurJeton
from app.ports.llm_client import Classification
from app.ports.pipeline_reponse import DemandeReponse, EvenementSSE
from tests.fakes.pipeline_reponse_faux import PipelineFaux
from tests.fakes.session_auth_faux import FauxSessionAuth
from tests.test_profil_auth import SUPABASE_URL, auth, base_migree, cle_ec, cle_rsa, construire, lire  # noqa: F401
from tests.test_roles import ADMIN, jeton_github  # noqa: F401
from tests.test_sessions_questions import (  # noqa: F401  (fixtures et aides réutilisées)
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


class Bloque:
    """Pipeline qui produit un jeton puis attend `libere` (jamais posé si le test ne le veut pas)."""

    def __init__(self, avant_jeton: bool = True) -> None:
        self.libere = asyncio.Event()
        self.avant_jeton = avant_jeton
        self.jetons_emis = 0

    async def classer(self, question, contexte, **_options):  # story 5.1 : classification et réécriture (port `classer`)
        return Classification("ok", 0, False, "Question autonome simulée.")

    async def executer(self, demande):
        if self.avant_jeton:
            yield EvenementSSE("jeton", {"texte": "partiel"})
            self.jetons_emis += 1
        await self.libere.wait()
        yield EvenementSSE("fin", {})


def semer(banc):
    """Session, question `ok` et réponse `en_generation` ; renvoie (propriétaire, session, question, réponse)."""
    proprietaire = profil_id(banc.dsn, EMAIL_ETUDIANT)
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        session_id = c.execute(
            "INSERT INTO sessions (proprietaire_id) VALUES (%s) RETURNING id", (proprietaire,)
        ).fetchone()[0]
        question = c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) "
            "VALUES (%s, 'utilisateur', 'q', 'ok', %s) RETURNING id",
            (session_id, uuid.uuid4()),
        ).fetchone()[0]
        reponse = c.execute(
            "INSERT INTO messages (session_id, role, statut, message_utilisateur_id) "
            "VALUES (%s, 'assistant', 'en_generation', %s) RETURNING id",
            (session_id, question),
        ).fetchone()[0]
    return proprietaire, session_id, question, reponse


def statut_de(banc, reponse):
    return lire(banc.dsn, "SELECT statut, contenu FROM messages WHERE id = %s", (reponse,))[0]


def flux_de(pool, pipeline, ids, maintien=10, delai_max=30):
    proprietaire, session_id, question, reponse = ids
    demande = DemandeReponse(proprietaire, session_id, question, reponse, "q")
    return chat_service.FluxReponse(pool, pipeline, demande, maintien, delai_max)


async def attendre(condition, essais=150):
    for _ in range(essais):
        if condition():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition jamais atteinte")


# --------------------------------------------------------------------------- finalisation sur abandon ou coupure


def test_generator_exit_pendant_un_yield_finalise_interrompue(banc):
    ids = semer(banc)

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            flux = flux_de(pool, Bloque(), ids)
            premiere = await flux.trames.__anext__()
            assert premiere.startswith("event: jeton")
            await flux.trames.aclose()  # abandon du générateur par Starlette : GeneratorExit au `yield`
        finally:
            await pool.close()

    asyncio.run(scenario())
    assert statut_de(banc, ids[3]) == ("interrompue", "partiel")


def test_annulation_pendant_l_attente_finalise_interrompue(banc):
    ids = semer(banc)

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            recus = []

            async def consommer():
                async for trame in flux_de(pool, Bloque(), ids).trames:
                    recus.append(trame)

            tache = asyncio.create_task(consommer())
            await attendre(lambda: recus)
            tache.cancel()
            with pytest.raises(asyncio.CancelledError):
                await tache
        finally:
            await pool.close()

    asyncio.run(scenario())
    assert statut_de(banc, ids[3]) == ("interrompue", "partiel")


def test_coupure_avant_la_premiere_iteration_finalise_quand_meme(banc):
    ids = semer(banc)

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            flux = flux_de(pool, Bloque(), ids)
            await flux.garantir()  # la réponse HTTP appelle `garantir` en `finally` même sans itération
            await flux.garantir()  # idempotent
        finally:
            await pool.close()

    asyncio.run(scenario())
    assert statut_de(banc, ids[3]) == ("interrompue", "")


class PoolLent:
    """Pool dont l'ouverture d'une connexion est retardée ou en panne (observe la finalisation)."""

    def __init__(self, pool, delai=0.0, panne=False) -> None:
        self.pool, self.delai, self.panne, self.appels = pool, delai, panne, 0

    def connection(self):
        self.appels += 1
        if self.panne:
            raise psycopg.OperationalError("panne simulée")
        pool, delai = self.pool, self.delai

        class Contexte:
            async def __aenter__(self_):
                await asyncio.sleep(delai)
                self_.c = pool.connection()
                return await self_.c.__aenter__()

            async def __aexit__(self_, *args):
                return await self_.c.__aexit__(*args)

        return Contexte()


def test_annulation_pendant_la_finalisation_de_fin_laisse_le_message_ok(banc):
    """État documenté : la finalisation est non annulable ; le message devient `ok`, le client n'a pas reçu `fin`."""
    ids = semer(banc)

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            recus = []
            pipeline = PipelineFaux([EvenementSSE("jeton", {"texte": "texte"}), EvenementSSE("fin", {})])

            async def consommer():
                async for trame in flux_de(PoolLent(pool, delai=0.3), pipeline, ids).trames:
                    recus.append(trame)

            tache = asyncio.create_task(consommer())
            await attendre(lambda: recus)
            await asyncio.sleep(0.1)  # le flux attend maintenant l'écriture de `fin`
            tache.cancel()
            with pytest.raises(asyncio.CancelledError):
                await tache
            await asyncio.sleep(0.8)  # l'écriture non annulable se termine
            assert len(recus) == 1 and recus[0].startswith("event: jeton")
        finally:
            await pool.close()

    asyncio.run(scenario())
    assert statut_de(banc, ids[3]) == ("ok", "texte")


# --------------------------------------------------------------------------- échec de finalisation


def test_echec_de_finalisation_n_envoie_pas_fin(banc, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(chat_service, "PAUSE_ENTRE_ESSAIS", 0)
    ids = semer(banc)
    sortie = []

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            panne = PoolLent(pool, panne=True)
            pipeline = PipelineFaux([EvenementSSE("jeton", {"texte": "SECRET-REPONSE"}), EvenementSSE("fin", {})])
            async for trame in flux_de(panne, pipeline, ids).trames:
                sortie.append(trame)
            assert panne.appels == chat_service.ESSAIS_FINALISATION  # un second essai court
        finally:
            await pool.close()

    asyncio.run(scenario())
    assert [analyser(b)[0] for b in trames("".join(sortie))] == ["jeton", "erreur"]
    assert "event: fin" not in "".join(sortie)
    assert analyser(trames("".join(sortie))[-1])[1] == chat_service.ERREUR_SERVICE_INDISPONIBLE
    assert statut_de(banc, ids[3])[0] == "en_generation"  # reclassé plus tard par le balayage
    for e in caplog.records:
        assert "SECRET-REPONSE" not in e.getMessage() + str(vars(e))


# --------------------------------------------------------------------------- contenu et ordre d'émission


def test_nul_dans_un_jeton_est_retire_du_texte_enregistre(fabrique):
    banc = fabrique(PipelineFaux([EvenementSSE("jeton", {"texte": "a\x00b"}), EvenementSSE("fin", {})]))
    session_id = creer(banc)
    r = envoyer(banc, session_id)
    assert r.status_code == 200 and "\\u0000" in r.text
    assert messages(banc.dsn, session_id)[1][1:3] == ("ab", "ok")


@pytest.mark.parametrize("terminal", ["jeton", "fin"])
def test_evenement_non_serialisable_donne_un_message_erreur_sans_ok(fabrique, terminal):
    evenements = [EvenementSSE("jeton", {"texte": "a"})]
    evenements.append(EvenementSSE(terminal, {"x": object()}))
    evenements.append(EvenementSSE("fin", {}))
    banc = fabrique(PipelineFaux(evenements))
    session_id = creer(banc)
    r = envoyer(banc, session_id)
    noms = [analyser(b)[0] for b in trames(r.text)]
    assert noms[-1] == "erreur" and "fin" not in noms
    assert messages(banc.dsn, session_id)[1][1:3] == ("a", "erreur")  # jamais `ok` suivi d'une `erreur`


def test_fin_emise_apres_finalisation_reussie(fabrique):
    banc = fabrique(PipelineFaux())
    session_id = creer(banc)
    r = envoyer(banc, session_id)
    assert [analyser(b)[0] for b in trames(r.text)] == ["jeton", "jeton", "fin"]
    assert messages(banc.dsn, session_id)[1][2] == "ok"


# --------------------------------------------------------------------------- délai maximal et pipeline à cheval sur les yield


def test_delai_maximal_de_generation_donne_une_erreur(fabrique):
    banc = fabrique(PipelineFaux(delai=5), GENERATION_DELAI_MAX_SECONDES="0.3")
    session_id = creer(banc)
    r = envoyer(banc, session_id)
    assert r.status_code == 200
    assert analyser(trames(r.text)[-1]) == ("erreur", chat_service.ERREUR_DELAI)
    assert messages(banc.dsn, session_id)[1][2] == "erreur"


def test_pipeline_avec_asyncio_timeout_a_cheval_sur_plusieurs_yield(fabrique):
    """Tous les événements sont tirés dans UNE tâche : un `asyncio.timeout` ouvert avant un `yield` reste valide."""

    class Pipeline:
        async def classer(self, question, contexte, **_options):  # story 5.1 : toute question est classée, même la première
            return Classification("ok", 0, False, "q")

        async def executer(self, demande):
            async with asyncio.timeout(5):
                yield EvenementSSE("jeton", {"texte": "a"})
                await asyncio.sleep(0.05)
                yield EvenementSSE("jeton", {"texte": "b"})
                await asyncio.sleep(0.05)
                yield EvenementSSE("fin", {})

    banc = fabrique(Pipeline())
    session_id = creer(banc)
    assert [analyser(b)[0] for b in trames(envoyer(banc, session_id).text)] == ["jeton", "jeton", "fin"]
    assert messages(banc.dsn, session_id)[1][1:3] == ("ab", "ok")


# --------------------------------------------------------------------------- balayage des messages orphelins


def test_balayage_reclasse_les_generations_trop_anciennes(banc):
    ancien = semer(banc)
    recent = semer(banc)
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("ALTER TABLE messages DISABLE TRIGGER messages_controle_maj")  # antidater : le trigger l'interdit
        c.execute("UPDATE messages SET cree_le = now() - interval '10 minutes' WHERE id = %s", (ancien[3],))
        c.execute("ALTER TABLE messages ENABLE TRIGGER messages_controle_maj")

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            assert await service.reclasser_generations_orphelines(pool, 300) == 1
            assert await service.reclasser_generations_orphelines(pool, 300) == 0
        finally:
            await pool.close()

    asyncio.run(scenario())
    assert statut_de(banc, ancien[3])[0] == "erreur"  # story 3.13 : `erreur` (et non plus `interrompue`)
    assert statut_de(banc, recent[3])[0] == "en_generation"
    assert lire(banc.dsn, "SELECT statut FROM messages WHERE id = %s", (ancien[2],)) == [("ok",)]  # la question reste


def test_balayage_au_demarrage_de_l_application(construire, base_migree):
    dsn = base_migree[0]
    with psycopg.connect(dsn, autocommit=True) as c:
        profil = uuid.uuid4()
        c.execute("INSERT INTO profils (id, email) VALUES (%s, 'a@example.com')", (profil,))
        s = c.execute("INSERT INTO sessions (proprietaire_id) VALUES (%s) RETURNING id", (profil,)).fetchone()[0]
        q = c.execute(
            "INSERT INTO messages (session_id, role, statut, client_message_id, cree_le) "
            "VALUES (%s, 'utilisateur', 'ok', gen_random_uuid(), now() - interval '1 hour') RETURNING id", (s,)
        ).fetchone()[0]
        r = c.execute(
            "INSERT INTO messages (session_id, role, statut, message_utilisateur_id, cree_le) "
            "VALUES (%s, 'assistant', 'en_generation', %s, now() - interval '1 hour') RETURNING id", (s, q)
        ).fetchone()[0]
    construire(INDEXATION_AUTOMATIQUE="true")  # le lifespan lance le balayage
    for _ in range(100):
        if lire(dsn, "SELECT statut FROM messages WHERE id = %s", (r,)) == [("erreur",)]:
            break
        import time

        time.sleep(0.05)
    assert lire(dsn, "SELECT statut FROM messages WHERE id = %s", (r,)) == [("erreur",)]  # story 3.13 : `erreur`


# --------------------------------------------------------------------------- bornes du corps


def test_corps_de_plus_de_64_kio_refuse_avant_lecture(banc):
    session_id = creer(banc)
    corps = json.dumps({"client_message_id": str(uuid.uuid4()), "contenu": "a" * 70_000}).encode()
    r = banc.client.post(
        f"{URL}/{session_id}/messages",
        content=corps,
        headers={**banc.etudiant, "Content-Type": "application/json"},
    )
    assert r.status_code == 422 and r.json()["code"] == "QUESTION_TROP_LONGUE" and r.json()["request_id"], r.text
    assert nb(banc.dsn, "messages") == 0 and banc.pipeline.appels == []


def test_contenu_de_plus_de_8000_caracteres_refuse_sans_ecriture(banc):
    session_id = creer(banc)
    for contenu in ("a" * 8001, " " * 8001, "a" * 3000):
        r = envoyer(banc, session_id, contenu)
        assert r.status_code == 422 and r.json()["code"] == "QUESTION_TROP_LONGUE", r.text
    assert nb(banc.dsn, "messages") == 0


# --------------------------------------------------------------------------- ASGI bas niveau


async def appeler(app, chemin, corps, entetes, sur_envoi, deconnecter, spec="2.3", deconnecte_des_le_debut=False):
    """Appel ASGI manuel : `deconnecter` posé = le client coupe ; `spec` 2.4 : l'envoi lève alors `OSError`."""
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": spec},
        "http_version": "1.1",
        "method": "POST",
        "path": chemin,
        "raw_path": chemin.encode(),
        "query_string": b"",
        "root_path": "",
        "scheme": "http",
        "server": ("test", 80),
        "client": ("test", 1),
        "headers": [(k.lower().encode(), v.encode()) for k, v in entetes.items()]
        + [(b"content-type", b"application/json"), (b"content-length", str(len(corps)).encode())],
    }
    envoye = {"corps": False}
    recus = []
    if deconnecte_des_le_debut:
        deconnecter.set()

    async def receive():
        if not envoye["corps"]:
            envoye["corps"] = True
            return {"type": "http.request", "body": corps, "more_body": False}
        await deconnecter.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        if spec == "2.4" and deconnecter.is_set():
            raise OSError("client déconnecté")
        recus.append(message)
        await sur_envoi(message)

    try:
        await app(scope, receive, send)
    except Exception:  # ClientDisconnect (ASGI 2.4)
        pass
    return recus


@pytest.fixture
def app_asgi(banc, faire_settings, cle_ec):
    def _fabriquer(pipeline):
        async def recuperer():
            return {"keys": [cle_ec.jwk]}

        reglages = faire_settings(
            DATABASE_URL=banc.dsn_app, SUPABASE_URL=SUPABASE_URL, ADMIN_EMAIL=ADMIN, SSE_MAINTIEN_SECONDES="0.1"
        )
        return creer_application(
            reglages,
            verificateur=VerificateurJeton(SUPABASE_URL, recuperer=recuperer),
            session_auth=FauxSessionAuth(),
            pipeline=pipeline,
        )

    return _fabriquer


def corps_question():
    return json.dumps({"client_message_id": str(uuid.uuid4()), "contenu": "Question ASGI"}).encode()


def test_asgi_envoi_incremental_sans_coupure(banc, app_asgi):
    pipeline = Bloque()
    app = app_asgi(pipeline)
    session_id = creer(banc)
    morceaux = []

    async def scenario():
        deconnecter = asyncio.Event()

        async def sur_envoi(message):
            if message["type"] == "http.response.body" and message.get("body"):
                morceaux.append((message["body"].decode(), pipeline.libere.is_set()))
                if b"event: jeton" in message["body"]:
                    await asyncio.sleep(0.05)
                    pipeline.libere.set()  # la suite n'est produite qu'après réception du premier jeton

        async with app.router.lifespan_context(app):
            await appeler(app, f"{URL}/{session_id}/messages", corps_question(), banc.etudiant, sur_envoi, deconnecter)

    asyncio.run(scenario())
    textes = [m[0] for m in morceaux if m[0]]
    assert textes[0].startswith("event: jeton") and morceaux[0][1] is False  # reçu avant la fin de la génération
    assert textes[-1].startswith("event: fin")
    assert messages(banc.dsn, session_id)[1][1:3] == ("partiel", "ok")


@pytest.mark.parametrize("spec", ["2.3", "2.4"])
def test_asgi_deconnexion_en_cours_de_flux_finalise_interrompue(banc, app_asgi, spec):
    pipeline = Bloque()
    app = app_asgi(pipeline)
    session_id = creer(banc)

    async def scenario():
        deconnecter = asyncio.Event()

        async def sur_envoi(message):
            if message["type"] == "http.response.body" and b"event: jeton" in message.get("body", b""):
                deconnecter.set()  # le client coupe après le premier jeton

        async with app.router.lifespan_context(app):
            await asyncio.wait_for(
                appeler(app, f"{URL}/{session_id}/messages", corps_question(), banc.etudiant, sur_envoi, deconnecter, spec),
                10,
            )
            await asyncio.sleep(0.3)  # un générateur abandonné (ASGI 2.4) est fermé par le ramasse-miettes asynchrone

    asyncio.run(scenario())
    assert messages(banc.dsn, session_id)[1][1:3] == ("partiel", "interrompue")


@pytest.mark.parametrize("spec", ["2.3", "2.4"])
def test_asgi_deconnexion_avant_la_premiere_iteration_finalise(banc, app_asgi, spec):
    pipeline = Bloque(avant_jeton=False)
    app = app_asgi(pipeline)
    session_id = creer(banc)

    async def scenario():
        async def sur_envoi(message):
            pass

        async with app.router.lifespan_context(app):
            await asyncio.wait_for(
                appeler(
                    app, f"{URL}/{session_id}/messages", corps_question(), banc.etudiant, sur_envoi,
                    asyncio.Event(), spec, deconnecte_des_le_debut=True,
                ),
                10,
            )

    asyncio.run(scenario())
    # La question est enregistrée avant le flux ; la réponse n'est jamais laissée `en_generation`.
    assert [m[0] for m in messages(banc.dsn, session_id)] == ["utilisateur", "assistant"]
    assert messages(banc.dsn, session_id)[1][2] == "interrompue"
