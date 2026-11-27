"""Story 3.13 (backend), correctifs de la relecture : jeton expiré, session d'authentification révoquée, renvoi d'une
question qui n'est pas la dernière, réponse `ok` visible, contrôle final annulé, course déterministe, configuration.

Aides et fixtures réutilisées de `test_renvoi_pannes_interruption.py`.
"""

import asyncio
import uuid
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

from app.core.deps import creer_pool
from app.modules.chat import service as chat_service
from app.modules.sessions import repository
from app.ports.pipeline_reponse import DemandeReponse, EvenementSSE
from app.ports.session_auth import EtatSession
from tests.fakes.pipeline_reponse_faux import PipelineFaux, evenements_simples
from tests.fakes.session_auth_faux import FauxSessionAuth
from tests.test_profil_auth import auth, base_migree, cle_ec, cle_rsa, construire, lire  # noqa: F401
from tests.test_renvoi_pannes_interruption import (  # noqa: F401
    Compteur,
    analyser,
    assistants,
    etat_complet,
    evenements,
    muter,
    semer_envoi,
    utilisateurs,
)
from tests.test_roles import ADMIN, jeton_github  # noqa: F401
from tests.test_sessions_flux_robustesse import attendre, semer  # noqa: F401
from tests.test_sessions_lecture import lire_messages
from tests.test_sessions_questions import QUESTION, banc, creer, envoyer, fabrique  # noqa: F401


def inserer(banc, requete, params=()):
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute(requete, params)


# --------------------------------------------------------------------------- renvoi : dernière question, réponse ok visible


def test_renvoi_d_une_question_qui_n_est_pas_la_derniere_409(banc):
    cmid = uuid.uuid4()
    sid, q, a = semer_envoi(banc, cmid, statut="erreur", reponse="x", age=60)
    inserer(
        banc,
        "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) VALUES (%s, 'utilisateur', 'Suivante', 'ok', %s)",
        (sid, uuid.uuid4()),
    )
    avant = etat_complet(banc.dsn, sid)
    r = envoyer(banc, sid, QUESTION, cmid=cmid)
    assert r.status_code == 409 and r.json()["code"] == "REGENERATION_IMPOSSIBLE"
    assert etat_complet(banc.dsn, sid) == avant and banc.pipeline.appels == []


def test_reponse_ok_visible_gagne_sur_une_regeneration_echouee(banc):
    cmid = uuid.uuid4()
    sid, q, a = semer_envoi(banc, cmid, statut="ok", reponse="Bonne réponse", age=60)
    inserer(
        banc,
        "INSERT INTO messages (session_id, role, contenu, statut, message_utilisateur_id, remplace_message_id) "
        "VALUES (%s, 'assistant', '', 'erreur', %s, %s)",
        (sid, q, a),
    )
    avant = etat_complet(banc.dsn, sid)
    rejeu = evenements(envoyer(banc, sid, QUESTION, cmid=cmid))
    assert [e[0] for e in rejeu] == ["jeton", "fin"] and rejeu[0][1] == {"texte": "Bonne réponse"}
    assert rejeu[1][1]["message_id"] == str(a)
    assert banc.pipeline.appels == [] and etat_complet(banc.dsn, sid) == avant  # pas de nouvelle génération


def test_ok_visible_et_regeneration_en_cours_409(banc):
    cmid = uuid.uuid4()
    sid, q, a = semer_envoi(banc, cmid, statut="ok", reponse="Bonne réponse", age=60)
    inserer(
        banc,
        "INSERT INTO messages (session_id, role, contenu, statut, message_utilisateur_id, remplace_message_id) "
        "VALUES (%s, 'assistant', '', 'en_generation', %s, %s)",
        (sid, q, a),
    )
    r = envoyer(banc, sid, QUESTION, cmid=cmid)
    assert r.status_code == 409 and r.json()["code"] == "REQUETE_INVALIDE" and banc.pipeline.appels == []


def test_renvoi_masque_toutes_les_reponses_erreur_de_la_question(banc):
    cmid = uuid.uuid4()
    sid, q, a = semer_envoi(banc, cmid, statut="erreur", reponse="x", age=120)
    inserer(
        banc,
        "INSERT INTO messages (session_id, role, contenu, statut, message_utilisateur_id, remplace_message_id) "
        "VALUES (%s, 'assistant', '', 'erreur', %s, %s)",
        (sid, q, a),
    )
    assert envoyer(banc, sid, QUESTION, cmid=cmid).status_code == 200
    (a1, b1, c1) = assistants(banc.dsn, sid)
    assert (a1[3], b1[3], c1[1], c1[3]) == (True, True, "ok", False) and c1[4] == b1[0]


def test_generation_vivante_n_est_pas_reclassee_par_un_get(banc):
    sid, q, a = semer_envoi(banc, uuid.uuid4(), statut="en_generation", age=290)  # sous le délai maximal (300 s)
    assert lire_messages(banc, sid).status_code == 200
    assert lire(banc.dsn, "SELECT statut FROM messages WHERE id = %s", (a,))[0][0] == "en_generation"


def test_renvoi_immediat_apres_connexion_expiree_en_flux(fabrique):
    pipeline = Compteur(n=200, delai=0.1)
    banc = fabrique(pipeline, FLUX_VERIFICATION_SECONDES="0.2")
    pipeline.avant = muter(banc, "auth")
    sid, cmid = creer(banc), uuid.uuid4()
    assert evenements(envoyer(banc, sid, cmid=cmid))[-1] == ("erreur", {"type": "panne", "code": "CONNEXION_EXPIREE"})
    banc.app.state.session_auth.etat = EtatSession.VALIDE
    pipeline.avant, pipeline.n, pipeline.emis, pipeline.delai = None, 3, 0, 0
    r = envoyer(banc, sid, cmid=cmid)  # pas de 409 pendant 5 minutes
    assert r.status_code == 200 and evenements(r)[-1][0] == "fin"
    (ancien, nouveau) = assistants(banc.dsn, sid)
    assert (ancien[1], ancien[2], ancien[3], nouveau[1]) == ("erreur", "", True, "ok")
    assert len(utilisateurs(banc.dsn, sid)) == 1


def test_config_delai_de_reclassement(faire_settings):
    from pydantic import ValidationError

    assert faire_settings().generation_orpheline_secondes == 360.0  # délai maximal + 60 s
    assert faire_settings(GENERATION_DELAI_MAX_SECONDES="100").generation_orpheline_secondes == 160.0
    assert faire_settings(GENERATION_ORPHELINE_SECONDES="330").generation_orpheline_secondes == 330.0
    for invalide in ("300", "329"):
        with pytest.raises(ValidationError):
            faire_settings(GENERATION_ORPHELINE_SECONDES=invalide)


# --------------------------------------------------------------------------- vérification : jeton expiré, base en panne


def verifier_flux(banc, etat, expire_a=None, horloge=None, pool=None):
    ids = semer(banc)

    async def scenario():
        reel = pool or creer_pool(banc.dsn_app)
        if pool is None:
            await reel.open()
        try:
            kwargs = {"horloge": horloge} if horloge else {}
            return await chat_service.VerificationFlux(
                reel, FauxSessionAuth(etat), "jeton", ids[0], ids[1], expire_a, **kwargs
            )()
        finally:
            if pool is None:
                await reel.close()

    return asyncio.run(scenario())


def test_jeton_expire_n_est_pas_une_revocation(banc):
    assert verifier_flux(banc, EtatSession.REVOQUEE, expire_a=1.0) is None  # exp dans le passé : session non interrogée
    assert verifier_flux(banc, EtatSession.REVOQUEE, expire_a=4e9) == chat_service.ERREUR_CONNEXION_EXPIREE
    assert verifier_flux(banc, EtatSession.VALIDE, expire_a=4e9) is None
    instants = iter([0.0, 10.0])  # expire PENDANT l'appel : pas une révocation
    assert verifier_flux(banc, EtatSession.REVOQUEE, expire_a=5.0, horloge=lambda: next(instants)) is None


def test_expiration_du_jeton_lue_sans_verifier_la_signature():
    import jwt

    from app.core.deps import expiration_du_jeton

    assert expiration_du_jeton(jwt.encode({"exp": 123}, "k" * 32, algorithm="HS256")) == 123.0
    assert expiration_du_jeton("pas-un-jeton") is None
    assert expiration_du_jeton(jwt.encode({}, "k" * 32, "HS256")) is None


def test_flux_continue_quand_le_jeton_expire_en_cours_de_flux(banc):
    ids = semer(banc)
    pipeline = Compteur(n=5, delai=0.05)

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            verif = chat_service.VerificationFlux(pool, FauxSessionAuth(EtatSession.REVOQUEE), "j", ids[0], ids[1], 1.0)
            demande = DemandeReponse(ids[0], ids[1], ids[2], ids[3], "q")
            flux = chat_service.FluxReponse(pool, pipeline, demande, 10, 30, verif, 0.05)
            return [analyser(t.strip())[0] async for t in flux.trames]
        finally:
            await pool.close()

    assert asyncio.run(scenario())[-1] == "fin"
    assert lire(banc.dsn, "SELECT statut FROM messages WHERE id = %s", (ids[3],)) == [("ok",)]


def test_base_en_panne_pendant_la_verification_ne_coupe_pas_le_flux(banc):
    class PoolEnPanne:
        def connection(self):
            raise psycopg.OperationalError("base indisponible")

    assert verifier_flux(banc, EtatSession.VALIDE, pool=PoolEnPanne()) is None
    assert verifier_flux(banc, EtatSession.REVOQUEE, pool=PoolEnPanne()) == chat_service.ERREUR_CONNEXION_EXPIREE


@pytest.mark.parametrize(
    ("verdict", "attendu"),
    [
        (None, ("ok", "m1 m2 ")),
        (chat_service.ERREUR_COMPTE_DESACTIVE, ("en_generation", "")),
        (chat_service.ERREUR_CONNEXION_EXPIREE, ("erreur", "")),
    ],
)
def test_annulation_pendant_le_controle_final_ne_degrade_pas_une_reponse_complete(banc, verdict, attendu):
    ids = semer(banc)

    async def verification_lente():
        await asyncio.sleep(0.3)
        return verdict

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            demande = DemandeReponse(ids[0], ids[1], ids[2], ids[3], "q")
            flux = chat_service.FluxReponse(pool, Compteur(n=2, delai=0), demande, 10, 30, verification_lente, 10)
            recus = []

            async def consommer():
                async for trame in flux.trames:
                    recus.append(trame)

            tache = asyncio.create_task(consommer())
            await attendre(lambda: len(recus) >= 2)
            await asyncio.sleep(0.1)  # le contrôle final est en cours
            tache.cancel()
            with pytest.raises(asyncio.CancelledError):
                await tache
            await flux.garantir()
        finally:
            await pool.close()

    asyncio.run(scenario())
    assert lire(banc.dsn, "SELECT statut, contenu FROM messages WHERE id = %s", (ids[3],))[0] == attendu  # jamais `interrompue`


# --------------------------------------------------------------------------- course déterministe


class PipelineBarriere(PipelineFaux):
    """La réécriture attend que `parties` requêtes l'aient atteinte : toutes ont alors passé le premier examen."""

    def __init__(self) -> None:
        super().__init__(delai=0.3)
        self.parties = 0
        self.arrivees = 0
        self.pret = asyncio.Event()

    async def classer(self, question, contexte, **_options):
        if self.parties:
            self.arrivees += 1
            if self.arrivees >= self.parties:
                self.pret.set()
            await asyncio.wait_for(self.pret.wait(), 10)
        return await super().classer(question, contexte)


def preparer_course(fabrique):
    banc = fabrique(PipelineBarriere())
    sid, cmid = creer(banc), uuid.uuid4()
    assert envoyer(banc, sid, "Première question ?").status_code == 200
    banc.pipeline.evenements = [EvenementSSE("jeton", {"texte": "x"})]  # sans `fin` : réponse en erreur
    banc.pipeline.panne = RuntimeError("panne")
    envoyer(banc, sid, "Deuxième question ?", cmid=cmid)
    banc.pipeline.evenements, banc.pipeline.panne = evenements_simples("ok"), None
    banc.pipeline.parties = 2
    return banc, sid, cmid


def deux_renvois(banc, sid, cmid):
    with ThreadPoolExecutor(max_workers=2) as pool:
        futurs = [pool.submit(envoyer, banc, sid, "Deuxième question ?", cmid) for _ in range(2)]
        return sorted(f.result().status_code for f in futurs)


def test_deux_renvois_ayant_passe_le_premier_examen_un_seul_gagne(fabrique):
    banc, sid, cmid = preparer_course(fabrique)
    assert deux_renvois(banc, sid, cmid) == [200, 409]
    assert banc.pipeline.arrivees == 2  # les deux avaient bien passé l'examen et la réécriture
    assert len(assistants(banc.dsn, sid)) == 3 and len(utilisateurs(banc.dsn, sid)) == 2  # un seul nouveau message


def test_la_course_echoue_sans_verrouiller_session(fabrique, monkeypatch):
    """Garde-fou du test précédent : sans le verrou de Session, les deux renvois créent chacun une réponse."""
    banc, sid, cmid = preparer_course(fabrique)
    arrivees = []
    pret = asyncio.Event()

    async def faux_verrou(connexion, session_id, proprietaire_id):
        arrivees.append(1)
        if len(arrivees) >= 2:
            pret.set()
        await asyncio.wait_for(pret.wait(), 10)  # les deux examinent AVANT que l'un n'ait écrit
        return True

    monkeypatch.setattr(repository, "verrouiller_session", faux_verrou)
    assert deux_renvois(banc, sid, cmid) == [200, 200]
    assert len(assistants(banc.dsn, sid)) == 4
