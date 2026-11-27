"""Story 7.10 : matrice AD-39, lignes d'infrastructure sans test existant : pool de connexions saturé (5 connexions) et panne de la base pendant la finalisation du message.

Mêmes moyens que `test_matrice_flux.py` : vrai routeur, vrai pipeline, vraie base de test, horloge simulée (les 5 s d'attente du pool sont franchies instantanément).
Les autres lignes d'infrastructure (Postgres indisponible ou lent, Auth, Storage) sont des tests existants des epics 2 à 5, ÉTIQUETÉS `matrice("<identifiant>")` et listés dans
`matrice.yaml` (ils ne sont ni dupliqués ni réécrits).

Lancement : `docker compose run --rm -T backend pytest -q tests/pannes/test_matrice_infra.py`.
"""

import asyncio
import time
import uuid
from contextlib import AsyncExitStack

import psycopg
import pytest

from app.core.deps import TAILLE_MAX_POOL
from app.modules.sessions import service as sessions_service
from tests.test_profil_auth import lire
from tests.test_sessions_questions import QUESTION, analyser, creer, envoyer, messages, trames


@pytest.mark.pannes
@pytest.mark.matrice("postgres.pool_sature")
@pytest.mark.filterwarnings("ignore:The executor did not finishing joining")
def test_pool_sature_503_service_indisponible_sans_blocage_ni_acces(fabrique_pannes):
    banc = fabrique_pannes()
    assert TAILLE_MAX_POOL == 5  # AD-39 : pool de 5 connexions
    portal = banc.client.portal

    async def preparer():
        return asyncio.Event(), asyncio.Event()

    pretes, liberer = portal.call(preparer)

    async def saturer():
        async with AsyncExitStack() as pile:
            for _ in range(TAILLE_MAX_POOL):
                await pile.enter_async_context(banc.app.state.pool.connection())
            pretes.set()
            await liberer.wait()

    tache = portal.start_task_soon(saturer)
    try:
        portal.call(pretes.wait)
        avance = banc.boucles[-1].avance
        reponse = banc.client.get("/api/v1/me", headers=banc.etudiant)  # aucune connexion libre : l'attente du pool (5 s) est dépassée
        assert reponse.status_code == 503 and reponse.json()["code"] == "SERVICE_INDISPONIBLE" and reponse.json()["request_id"], reponse.text
        assert "email" not in reponse.text and "postgres" not in reponse.text.lower()  # aucun accès accordé, aucun détail d'infrastructure
        assert 4.9 <= banc.boucles[-1].avance - avance < 60 and time.monotonic() - banc.debut < 30  # attente SIMULÉE de 5 s, pas un blocage
    finally:
        portal.call(liberer.set)  # sans cela l'arrêt de l'application attendrait indéfiniment les connexions
        tache.result(timeout=10)
    assert banc.client.get("/api/v1/me", headers=banc.etudiant).status_code == 200  # le service repart dès que les connexions sont rendues


@pytest.mark.pannes
@pytest.mark.matrice("postgres.finalisation_en_panne")
@pytest.mark.filterwarnings("ignore:The executor did not finishing joining")
def test_panne_de_la_base_pendant_la_finalisation_laisse_en_generation_et_la_reprise_rejoue_sans_doublon(fabrique_pannes, monkeypatch):
    banc = fabrique_pannes()
    session_id = creer(banc)
    cmid = uuid.uuid4()
    original = sessions_service.finaliser_message

    async def base_en_panne(*arguments, **options):
        raise psycopg.OperationalError("connexion perdue postgresql://secret@hote/base")

    monkeypatch.setattr(sessions_service, "finaliser_message", base_en_panne)
    reponse = envoyer(banc, session_id, QUESTION, cmid=cmid)
    evenements = [analyser(b) for b in trames(reponse.text)]
    assert evenements[-1][0] == "erreur" and "fin" not in [n for n, _ in evenements]  # `fin` n'est jamais émis avant l'écriture finale
    assert "postgresql://" not in reponse.text and "secret" not in reponse.text
    ligne = lire(banc.dsn, "SELECT statut, contenu, masquee FROM messages WHERE session_id = %s AND role = 'assistant'", (session_id,))
    assert [(statut, contenu) for statut, contenu, _ in ligne] == [("en_generation", "")]  # message non finalisé : jamais affiché comme réponse
    visibles = banc.client.get(f"/api/v1/sessions/{session_id}/messages", headers=banc.etudiant).json()["items"]
    assert [m["role"] for m in visibles if m["role"] == "assistant" and m.get("contenu")] == []  # aucune réponse affichée
    monkeypatch.setattr(sessions_service, "finaliser_message", original)
    # reprise du client : le message `en_generation` est reclassé en `erreur` au-delà de 5 minutes, puis « Renvoyer » rejoue avec le même `client_message_id`
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("ALTER TABLE messages DISABLE TRIGGER messages_controle_maj")  # antidater : le trigger l'interdit (même méthode que test_sessions_flux_robustesse)
        c.execute("UPDATE messages SET cree_le = now() - interval '10 minutes' WHERE session_id = %s", (session_id,))  # la question aussi : l'ordre question puis réponse est conservé
        c.execute("ALTER TABLE messages ENABLE TRIGGER messages_controle_maj")
    rejeu = envoyer(banc, session_id, QUESTION, cmid=cmid)
    assert rejeu.status_code == 200 and [analyser(b)[0] for b in trames(rejeu.text)][-1] == "fin", rejeu.text
    finales = messages(banc.dsn, session_id)
    assert len([m for m in finales if m[0] == "utilisateur"]) == 1  # aucune question en double
    assert [m[2] for m in finales if m[0] == "assistant"].count("ok") == 1
