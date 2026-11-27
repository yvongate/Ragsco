"""Story 3.13 (backend) : arrêt d'une génération, pannes en flux, renvoi d'une question et reclassement à 5 minutes.

Même banc que `test_sessions_questions.py` (faux pipeline, vraie base Postgres, rôle applicatif `ragsco_app`). Aucun appel
réseau. Contrat du rejeu d'une Réponse `ok` : un événement `jeton` (texte complet) puis `sources` puis `fin`.
"""

import asyncio
import json
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from psycopg.rows import dict_row

from app.core.deps import creer_pool
from app.modules.chat import schemas as schemas_chat
from app.modules.sessions import repository, service
from app.ports.llm_client import Classification, LLMIndisponible
from app.ports.pipeline_reponse import EvenementSSE, ProductionSources, SourceWebProduite
from app.ports.session_auth import EtatSession
from tests.fakes.pipeline_reponse_faux import PipelineFaux, evenements_simples
from tests.test_profil_auth import auth, base_migree, cle_ec, cle_rsa, construire, lire  # noqa: F401
from tests.test_roles import ADMIN, jeton_github  # noqa: F401
from tests.test_sessions_flux_robustesse import (  # noqa: F401  (fixtures et aides réutilisées)
    Bloque,
    app_asgi,
    appeler,
    attendre,
    corps_question,
    flux_de,
    semer,
)
from tests.test_sessions_lecture import lire_messages
from tests.test_sessions_questions import (  # noqa: F401
    EMAIL_AUTRE,
    EMAIL_ETUDIANT,
    QUESTION,
    URL,
    analyser,
    banc,
    creer,
    envoyer,
    fabrique,
    messages,
    nb,
    profil_id,
    session_en_base,
    trames,
)


class Compteur:
    """Faux pipeline qui compte les jetons produits (`emis`) et note la fermeture de son générateur (`arrete`) : sans `n`,
    il produit sans fin (un appel au modèle qui ne s'arrête que si on l'annule)."""

    def __init__(self, n=None, delai=0.02, avant=None) -> None:
        self.n, self.delai, self.avant = n, delai, avant
        self.emis = 0
        self.arrete = False

    async def classer(self, question, contexte, **_options):  # story 5.1 : classification et réécriture (port `classer`)
        return Classification("ok", 0, False, "Question autonome simulée.")

    async def executer(self, demande):
        if self.avant is not None:
            self.avant(demande)
        try:
            while self.n is None or self.emis < self.n:
                self.emis += 1
                yield EvenementSSE("jeton", {"texte": f"m{self.emis} "})
                if self.delai:
                    await asyncio.sleep(self.delai)
            yield EvenementSSE("fin", {})
        finally:
            self.arrete = True


# --------------------------------------------------------------------------- aides


def semer_envoi(banc, cmid, statut="erreur", reponse="", age=0, contenu=QUESTION, email=EMAIL_ETUDIANT):
    """Session avec une question `ok` (identifiant `cmid`) et UNE réponse du statut demandé créée il y a `age` secondes."""
    proprietaire = profil_id(banc.dsn, email)
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        sid = c.execute(
            "INSERT INTO sessions (proprietaire_id, titre) VALUES (%s, 'Titre posé') RETURNING id", (proprietaire,)
        ).fetchone()[0]
        q = c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, client_message_id, cree_le) "
            "VALUES (%s, 'utilisateur', %s, 'ok', %s, now() - make_interval(secs => %s)) RETURNING id",
            (sid, contenu, cmid, age + 5),
        ).fetchone()[0]
        a = c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, message_utilisateur_id, cree_le) "
            "VALUES (%s, 'assistant', %s, %s, %s, now() - make_interval(secs => %s)) RETURNING id",
            (sid, reponse, statut, q, age),
        ).fetchone()[0]
    return str(sid), q, a


def assistants(dsn, sid):
    return lire(
        dsn,
        "SELECT id, statut, contenu, masquee, remplace_message_id, message_utilisateur_id FROM messages "
        "WHERE session_id = %s AND role = 'assistant' ORDER BY cree_le, id",
        (sid,),
    )


def utilisateurs(dsn, sid):
    return lire(dsn, "SELECT id, contenu FROM messages WHERE session_id = %s AND role = 'utilisateur'", (sid,))


def evenements(reponse):
    return [analyser(b) for b in trames(reponse.text)]


def etat_complet(dsn, sid):
    return (
        lire(dsn, "SELECT id, role, contenu, statut, masquee FROM messages WHERE session_id = %s ORDER BY cree_le, id", (sid,)),
        lire(dsn, "SELECT titre, maj_le FROM sessions WHERE id = %s", (sid,)),
    )


def web():
    return SourceWebProduite(1, "Titre", "https://exemple.fr/page", "exemple.fr", "Extrait")


def pipeline_avec_source_web():
    return [
        EvenementSSE("jeton", {"texte": "Selon le web [1]"}),
        EvenementSSE("citations", {}, ProductionSources("Selon le web [1]", (), (web(),))),
        EvenementSSE("fin", {"decision": "web", "issue": "ok"}),
    ]


# --------------------------------------------------------------------------- (1) Stop = fermeture de la connexion


def test_stop_ferme_la_connexion_aucun_appel_modele_ensuite(banc, app_asgi):
    pipeline = Compteur()  # génération sans fin : seule l'annulation l'arrête
    app = app_asgi(pipeline)
    sid = creer(banc)
    corps = []

    async def scenario():
        deconnecter = asyncio.Event()

        async def sur_envoi(message):
            corps.append(message.get("body", b"").decode())
            if "".join(corps).count("event: jeton") >= 3:
                deconnecter.set()  # l'Étudiant active Stop : le client interrompt la lecture

        async with app.router.lifespan_context(app):
            await asyncio.wait_for(
                appeler(app, f"{URL}/{sid}/messages", corps_question(), banc.etudiant, sur_envoi, deconnecter), 10
            )
            await asyncio.sleep(0.3)
            emis = pipeline.emis
            await asyncio.sleep(0.4)
            assert pipeline.emis == emis, "le modèle a continué à produire après l'interruption"
            assert pipeline.arrete  # le générateur du pipeline (donc l'appel au modèle) a été fermé par l'annulation

    asyncio.run(scenario())
    recu = "".join(corps)
    ligne = lire(banc.dsn, "SELECT statut, contenu, decision, issue FROM messages WHERE role = 'assistant'")[0]
    assert ligne[0] == "interrompue" and ligne[2] is None and ligne[3] is None  # sans décision ni contrôle
    assert ligne[1].startswith("m1 m2 m3 ")  # le texte reçu est conservé
    assert "event: fin" not in recu and "event: sources" not in recu and "event: erreur" not in recu
    assert nb(banc.dsn, "sources_citees") == 0


def test_message_interrompu_exclu_du_contexte_et_sans_pouces(banc):
    sid, q, a = semer_envoi(banc, uuid.uuid4(), statut="interrompue", reponse="texte partiel")
    proprietaire = profil_id(banc.dsn, EMAIL_ETUDIANT)

    async def contexte():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            async with pool.connection() as c:
                return await service.construire_contexte(c, proprietaire, uuid.UUID(sid))
        finally:
            await pool.close()

    assert [m.role for m in asyncio.run(contexte()).messages] == ["utilisateur"]  # la question seule : pas de réponse interrompue
    item = [m for m in lire_messages(banc, sid).json()["items"] if m["role"] == "assistant"][0]
    assert item["statut"] == "interrompue" and item["contenu"] == "texte partiel" and item["evaluation"] is None
    r = banc.client.put(f"{URL}/{sid}/messages/{a}/evaluation", json={"evaluation": "positive"}, headers=banc.etudiant)
    assert r.status_code == 409  # pas de pouces d'évaluation


# --------------------------------------------------------------------------- (2) renvoi après panne


def test_renvoi_apres_erreur_meme_client_message_id(banc, monkeypatch):
    appels_hook = []
    original = service.invalider_si_absorbe

    async def espion(connexion, session_id, proprietaire_id, masques):
        appels_hook.append((session_id, list(masques)))
        await original(connexion, session_id, proprietaire_id, masques)

    monkeypatch.setattr(service, "invalider_si_absorbe", espion)
    sid = creer(banc)
    cmid = uuid.uuid4()
    banc.pipeline.evenements = [EvenementSSE("jeton", {"texte": "partiel"})]
    banc.pipeline.panne = RuntimeError("panne")
    r = envoyer(banc, sid, QUESTION, cmid=cmid)
    assert [e[0] for e in evenements(r)] == ["jeton", "erreur"]
    avant = session_en_base(banc.dsn, sid)
    banc.pipeline.evenements = evenements_simples("Bonne", " réponse")
    banc.pipeline.panne = None
    r = envoyer(banc, sid, f"  {QUESTION}  ", cmid=cmid)  # même contenu après normalisation (strip)
    assert r.status_code == 200 and [e[0] for e in evenements(r)] == ["jeton", "jeton", "fin"]
    assert len(utilisateurs(banc.dsn, sid)) == 1  # aucune nouvelle question
    (a, b) = assistants(banc.dsn, sid)
    assert (a[1], a[2], a[3]) == ("erreur", "partiel", True)  # l'ancienne réponse en erreur est masquée à la finalisation
    assert (b[1], b[2], b[3]) == ("ok", "Bonne réponse", False)
    assert b[4] == a[0] and a[5] == b[5]  # liée à l'ancienne ET à la même question
    apres = session_en_base(banc.dsn, sid)
    assert apres[0] == avant[0] and apres[2] > avant[2]  # titre intact, maj_le mis à jour
    assert appels_hook == [(uuid.UUID(sid), [a[0]])]  # hook invalider_resume, même transaction que la finalisation
    items = lire_messages(banc, sid).json()["items"]
    assert [m["role"] for m in items] == ["utilisateur", "assistant"] and items[1]["contenu"] == "Bonne réponse"
    assert len(banc.pipeline.appels) == 2


def test_renvoi_refait_la_reecriture_avec_un_contexte_arrete_avant_la_question(banc):
    sid = creer(banc)
    assert envoyer(banc, sid, "Première question ?").status_code == 200
    banc.pipeline.evenements = [EvenementSSE("jeton", {"texte": "x"})]  # sans `fin` : la panne laisse la réponse en `erreur`
    banc.pipeline.panne = RuntimeError("panne")
    cmid = uuid.uuid4()
    envoyer(banc, sid, "Deuxième question ?", cmid=cmid)
    assert len(banc.pipeline.appels_reecriture) == 2  # story 5.1 : la première question est aussi classée
    banc.pipeline.evenements = evenements_simples("Réponse")
    banc.pipeline.panne = None
    assert envoyer(banc, sid, "Deuxième question ?", cmid=cmid).status_code == 200
    assert len(banc.pipeline.appels_reecriture) == 3  # la réécriture est refaite pour un renvoi
    question, contexte = banc.pipeline.appels_reecriture[2]
    assert question == "Deuxième question ?"
    assert [m.contenu for m in contexte.messages if m.role == "utilisateur"] == ["Première question ?"]  # pas elle-même
    assert len(contexte.messages) == 2
    assert banc.pipeline.appels[-1].question_autonome == banc.pipeline.question_autonome


@pytest.mark.parametrize("statut", ["erreur", "interrompue", "retiree"])
def test_renvoi_cree_une_nouvelle_generation_sans_jamais_rejouer(banc, statut):
    cmid = uuid.uuid4()
    ancien_texte = "ancien texte"  # y compris pour `retiree` : son texte n'est jamais rejoué
    sid, q, a = semer_envoi(banc, cmid, statut=statut, reponse="" if statut == "retiree" else ancien_texte)
    r = envoyer(banc, sid, QUESTION, cmid=cmid)
    assert r.status_code == 200 and "ancien texte" not in r.text
    assert len(banc.pipeline.appels) == 1 and banc.pipeline.appels[0].message_utilisateur_id == q
    assert len(utilisateurs(banc.dsn, sid)) == 1
    (ancien, nouveau) = assistants(banc.dsn, sid)
    assert ancien[0] == a and ancien[3] is True and nouveau[1] == "ok" and nouveau[4] == a and nouveau[3] is False
    assert session_en_base(banc.dsn, sid)[0] == "Titre posé"


def test_renvoi_apres_503_avant_le_flux_suit_le_chemin_normal(banc):
    sid = creer(banc)
    assert envoyer(banc, sid, "Première question ?").status_code == 200
    banc.pipeline.panne_reecriture = LLMIndisponible("hors service")
    cmid = uuid.uuid4()
    avant = etat_complet(banc.dsn, sid)
    r = envoyer(banc, sid, "Deuxième question ?", cmid=cmid)
    assert r.status_code == 503 and r.json()["code"] == "FOURNISSEUR_IA_INDISPONIBLE"
    assert etat_complet(banc.dsn, sid) == avant  # rien d'enregistré
    banc.pipeline.panne_reecriture = None
    assert envoyer(banc, sid, "Deuxième question ?", cmid=cmid).status_code == 200
    assert len(utilisateurs(banc.dsn, sid)) == 2 and len(assistants(banc.dsn, sid)) == 2


# --------------------------------------------------------------------------- rejeu d'une réponse ok


def test_rejeu_d_une_reponse_ok_sans_appel_modele_ni_reecriture(banc):
    sid = creer(banc)
    assert envoyer(banc, sid, "Première question ?").status_code == 200
    banc.pipeline.evenements = pipeline_avec_source_web()
    cmid = uuid.uuid4()
    premier = evenements(envoyer(banc, sid, QUESTION, cmid=cmid))
    appels, reecritures = len(banc.pipeline.appels), len(banc.pipeline.appels_reecriture)
    avant = etat_complet(banc.dsn, sid)
    r = envoyer(banc, sid, QUESTION, cmid=cmid)
    rejeu = evenements(r)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    assert [e[0] for e in rejeu] == ["jeton", "sources", "fin"]
    assert len(banc.pipeline.appels) == appels and len(banc.pipeline.appels_reecriture) == reecritures  # aucun appel
    assert etat_complet(banc.dsn, sid) == avant  # rien d'écrit, maj_le intact
    assert rejeu[0][1] == {"texte": "Selon le web [1]"}  # contrat : texte complet en un jeton
    sources_premier = next(d for n, d in premier if n == "sources")
    assert rejeu[1][1] == sources_premier and rejeu[1][1]["web"][0]["titre"] == "Titre"
    reponse_id = str(assistants(banc.dsn, sid)[-1][0])
    fin = rejeu[2][1]
    assert fin["message_id"] == reponse_id == rejeu[1][1]["message_id"]
    assert (fin["decision"], fin["issue"], fin["web_non_consulte"], fin["sujet_sensible"]) == ("web", "ok", False, False)
    for nom, donnees in rejeu:  # chaque événement respecte le contrat SSE
        schemas_chat.EVENEMENTS[nom].model_validate(donnees)


def test_rejeu_sans_texte_ni_source_emet_seulement_fin(banc):
    sid = creer(banc)
    banc.pipeline.evenements = [EvenementSSE("fin", {"decision": "web", "issue": "AUCUNE_SOURCE_FIABLE"})]
    cmid = uuid.uuid4()
    assert envoyer(banc, sid, QUESTION, cmid=cmid).status_code == 200
    rejeu = evenements(envoyer(banc, sid, QUESTION, cmid=cmid))
    assert [e[0] for e in rejeu] == ["fin"] and rejeu[0][1]["issue"] == "AUCUNE_SOURCE_FIABLE"
    assert len(banc.pipeline.appels) == 1


def test_rejeu_non_declenche_par_une_autre_session_ni_un_autre_contenu(banc):
    cmid = uuid.uuid4()
    une = creer(banc)
    assert envoyer(banc, une, QUESTION, cmid=cmid).status_code == 200
    avant = etat_complet(banc.dsn, une)
    # Autre contenu : 422 sans effet.
    r = envoyer(banc, une, "Une toute autre question ?", cmid=cmid)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE"
    assert etat_complet(banc.dsn, une) == avant and len(banc.pipeline.appels) == 1
    # Deux Sessions peuvent réutiliser le même identifiant : nouvelle question dans l'autre Session, rien de rejoué.
    autre = creer(banc)
    r = envoyer(banc, autre, "Une toute autre question ?", cmid=cmid)
    assert r.status_code == 200 and "Bonjour" in r.text and len(banc.pipeline.appels) == 2
    assert etat_complet(banc.dsn, une) == avant and len(utilisateurs(banc.dsn, autre)) == 1


@pytest.mark.parametrize("statut", ["ok", "erreur", "interrompue", "retiree"])
def test_autre_contenu_422_sans_effet_quel_que_soit_l_etat(banc, statut):
    cmid = uuid.uuid4()
    sid, q, a = semer_envoi(banc, cmid, statut=statut, reponse="" if statut == "retiree" else "texte")
    avant = etat_complet(banc.dsn, sid)
    r = envoyer(banc, sid, "Autre contenu", cmid=cmid)
    assert r.status_code == 422 and r.json()["code"] == "REQUETE_INVALIDE"
    assert etat_complet(banc.dsn, sid) == avant and banc.pipeline.appels == []


def test_double_envoi_simultane_en_generation_recente_409(banc):
    cmid = uuid.uuid4()
    sid, q, a = semer_envoi(banc, cmid, statut="en_generation", age=10)
    avant = etat_complet(banc.dsn, sid)
    r = envoyer(banc, sid, QUESTION, cmid=cmid)
    assert r.status_code == 409 and r.json()["code"] == "REQUETE_INVALIDE"
    assert etat_complet(banc.dsn, sid) == avant  # aucune seconde génération
    assert banc.pipeline.appels == [] and banc.pipeline.appels_reecriture == []


def test_renvois_simultanes_un_seul_gagne(fabrique):
    banc = fabrique(PipelineFaux(delai=0.5))  # la génération du premier dure encore quand le second est examiné
    cmid = uuid.uuid4()
    sid, q, a = semer_envoi(banc, cmid, statut="erreur", reponse="x")
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuts = sorted(f.result().status_code for f in [pool.submit(envoyer, banc, sid, QUESTION, cmid) for _ in range(2)])
    assert statuts == [200, 409]
    assert len(assistants(banc.dsn, sid)) == 2 and len(utilisateurs(banc.dsn, sid)) == 1


def test_journaux_sans_texte_de_question(banc, caplog):
    caplog.set_level(logging.DEBUG)
    cmid = uuid.uuid4()
    secret = "Question secrete sur les routeurs ?"
    banc.pipeline.panne = RuntimeError("panne")
    envoyer(banc, creer(banc), secret, cmid=cmid)
    sid = lire(banc.dsn, "SELECT session_id FROM messages LIMIT 1")[0][0]
    banc.pipeline.panne = None
    envoyer(banc, sid, secret, cmid=cmid)  # renvoi puis rejeu
    envoyer(banc, sid, secret, cmid=cmid)
    assert "secrete" not in caplog.text


# --------------------------------------------------------------------------- (3) reclassement à 5 minutes


@pytest.mark.parametrize(("age", "reclasse"), [(299, False), (301, True)])
def test_get_reclasse_en_erreur_apres_5_minutes_limite_exacte(fabrique, age, reclasse):
    banc = fabrique(GENERATION_DELAI_MAX_SECONDES="100", GENERATION_ORPHELINE_SECONDES="300")
    sid, q, a = semer_envoi(banc, uuid.uuid4(), statut="en_generation", age=age)
    r = lire_messages(banc, sid)
    assert r.status_code == 200
    statut = lire(banc.dsn, "SELECT statut FROM messages WHERE id = %s", (a,))[0][0]
    assert statut == ("erreur" if reclasse else "en_generation")
    assert [m["statut"] for m in r.json()["items"]] == (["ok", "erreur"] if reclasse else ["ok"])


@pytest.mark.parametrize(("age", "code"), [(299, 409), (301, 200)])
def test_post_reclasse_avant_la_regle_du_409_limite_exacte(fabrique, age, code):
    banc = fabrique(GENERATION_DELAI_MAX_SECONDES="100", GENERATION_ORPHELINE_SECONDES="300")
    cmid = uuid.uuid4()
    sid, q, a = semer_envoi(banc, cmid, statut="en_generation", age=age)
    r = envoyer(banc, sid, QUESTION, cmid=cmid)
    assert r.status_code == code
    if code == 409:
        assert lire(banc.dsn, "SELECT statut FROM messages WHERE id = %s", (a,))[0][0] == "en_generation"
    else:
        (ancien, nouveau) = assistants(banc.dsn, sid)  # l'orpheline reclassée `erreur` est renvoyable, puis masquée
        assert (ancien[1], ancien[3], nouveau[1], nouveau[4]) == ("erreur", True, "ok", a)


def test_delai_de_reclassement_en_configuration(fabrique):
    banc = fabrique(GENERATION_DELAI_MAX_SECONDES="10", GENERATION_ORPHELINE_SECONDES="60")
    court, _, a_court = semer_envoi(banc, uuid.uuid4(), statut="en_generation", age=59)
    long, _, a_long = semer_envoi(banc, uuid.uuid4(), statut="en_generation", age=61)
    lire_messages(banc, court)
    lire_messages(banc, long)
    assert lire(banc.dsn, "SELECT statut FROM messages WHERE id = %s", (a_court,))[0][0] == "en_generation"
    assert lire(banc.dsn, "SELECT statut FROM messages WHERE id = %s", (a_long,))[0][0] == "erreur"


def test_reclassement_session_supprimee_ou_d_autrui_ne_ressuscite_rien(banc):
    sid, q, a = semer_envoi(banc, uuid.uuid4(), statut="en_generation", age=600)
    proprietaire = profil_id(banc.dsn, EMAIL_ETUDIANT)
    autre = profil_id(banc.dsn, EMAIL_AUTRE)
    assert lire_messages(banc, sid, banc.autre).status_code == 404  # Session d'autrui : aucune ligne reclassée
    assert lire(banc.dsn, "SELECT statut FROM messages WHERE id = %s", (a,))[0][0] == "en_generation"

    async def reclasser(propr, session):
        async with await psycopg.AsyncConnection.connect(banc.dsn_app, row_factory=dict_row, autocommit=True) as c:
            return await service.reclasser_generations_expirees(c, propr, uuid.UUID(session), 300)

    assert asyncio.run(reclasser(autre, sid)) == 0  # propriétaire conditionné dans la requête
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("DELETE FROM sessions WHERE id = %s", (sid,))  # Session supprimée entre-temps
    assert asyncio.run(reclasser(proprietaire, sid)) == 0
    assert nb(banc.dsn, "messages") == 0 and nb(banc.dsn, "sessions") == 0  # aucune ligne ressuscitée
    assert lire_messages(banc, sid).status_code == 404 and nb(banc.dsn, "messages") == 0


# --------------------------------------------------------------------------- (4) vérification périodique du flux


def muter(banc, cas):
    """Provoque, au début de la génération (le flux est ouvert), l'échec de vérification `cas`."""

    def _muter(demande):
        if cas == "compte":
            with psycopg.connect(banc.dsn, autocommit=True) as c:
                c.execute("UPDATE profils SET actif = false WHERE id = %s", (demande.proprietaire_id,))
        elif cas == "session":
            with psycopg.connect(banc.dsn, autocommit=True) as c:
                c.execute("DELETE FROM sessions WHERE id = %s", (demande.session_id,))
        elif cas == "auth":
            banc.app.state.session_auth.etat = EtatSession.REVOQUEE
        elif cas == "auth_indisponible":
            banc.app.state.session_auth.etat = EtatSession.INDISPONIBLE

    return _muter


CODES = {"compte": "COMPTE_DESACTIVE", "session": "SESSION_SUPPRIMEE", "auth": "CONNEXION_EXPIREE"}


@pytest.mark.parametrize("cas", ["compte", "session", "auth"])
@pytest.mark.matrice("auth.revoquee_pendant_flux")
def test_verification_toutes_les_10_s_arrete_la_generation_et_n_ecrit_rien(fabrique, cas):
    pipeline = Compteur(n=200, delai=0.1)
    banc = fabrique(pipeline, FLUX_VERIFICATION_SECONDES="0.2")
    pipeline.avant = muter(banc, cas)
    sid = creer(banc)
    r = envoyer(banc, sid)
    assert r.status_code == 200
    evts = evenements(r)
    assert evts[-1] == ("erreur", {"type": "panne", "code": CODES[cas]})
    assert "fin" not in [e[0] for e in evts]
    assert pipeline.emis < 20 and pipeline.arrete  # la génération est arrêtée : plus d'appel au modèle
    if cas == "session":
        assert nb(banc.dsn, "messages") == 0 and nb(banc.dsn, "sessions") == 0  # rien n'est ressuscité
    else:  # compte désactivé : rien d'écrit ; session d'authentification révoquée : `erreur` SANS texte (renvoi possible)
        attendu = ("erreur", "") if cas == "auth" else ("en_generation", "")
        assert lire(banc.dsn, "SELECT statut, contenu FROM messages WHERE role = 'assistant'") == [attendu]


@pytest.mark.parametrize("cas", ["compte", "session", "auth"])
def test_verification_avant_l_ecriture_finale_n_ecrit_rien(fabrique, cas):
    pipeline = Compteur(n=3, delai=0)  # trop rapide pour l'échéance de 10 s : seul le contrôle final intervient
    banc = fabrique(pipeline)
    pipeline.avant = muter(banc, cas)
    sid = creer(banc)
    evts = evenements(envoyer(banc, sid))
    assert evts[-1] == ("erreur", {"type": "panne", "code": CODES[cas]})
    assert "fin" not in [e[0] for e in evts] and "sources" not in [e[0] for e in evts]
    if cas == "session":
        assert nb(banc.dsn, "messages") == 0 and nb(banc.dsn, "sessions") == 0
    else:
        attendu = ("erreur", "") if cas == "auth" else ("en_generation", "")
        assert lire(banc.dsn, "SELECT statut, contenu FROM messages WHERE role = 'assistant'") == [attendu]


def test_verification_pipeline_en_erreur_n_ecrit_pas_le_message_erreur_si_compte_desactive(fabrique):
    pipeline = PipelineFaux(evenements=[EvenementSSE("jeton", {"texte": "x"})], panne=RuntimeError("panne"))
    banc = fabrique(pipeline)
    pipeline.avant = muter(banc, "compte")
    evts = evenements(envoyer(banc, creer(banc)))
    assert evts[-1] == ("erreur", {"type": "panne", "code": "COMPTE_DESACTIVE"})
    assert lire(banc.dsn, "SELECT statut, contenu FROM messages WHERE role = 'assistant'") == [("en_generation", "")]


@pytest.mark.matrice("auth.indisponible_pendant_flux")
def test_verification_session_auth_indisponible_ne_coupe_pas_la_generation(fabrique):
    pipeline = Compteur(n=3, delai=0)
    banc = fabrique(pipeline)
    pipeline.avant = muter(banc, "auth_indisponible")
    evts = evenements(envoyer(banc, creer(banc)))
    assert evts[-1][0] == "fin"
    assert lire(banc.dsn, "SELECT statut FROM messages WHERE role = 'assistant'") == [("ok",)]


def test_verification_normale_laisse_aboutir_et_appelle_la_session_d_authentification(fabrique):
    pipeline = Compteur(n=3, delai=0)
    banc = fabrique(pipeline)
    avant = banc.app.state.session_auth.appels
    assert evenements(envoyer(banc, creer(banc)))[-1][0] == "fin"
    assert banc.app.state.session_auth.appels >= avant + 2  # requête + contrôle avant l'écriture finale


# --------------------------------------------------------------------------- (5) écriture finale sans Session


def test_ecriture_finale_sans_session_ne_ressuscite_rien(banc):
    ids = semer(banc)
    pipeline = Bloque()

    async def scenario():
        pool = creer_pool(banc.dsn_app)
        await pool.open()
        try:
            flux = flux_de(pool, pipeline, ids)
            assert (await flux.trames.__anext__()).startswith("event: jeton")
            with psycopg.connect(banc.dsn, autocommit=True) as c:
                c.execute("DELETE FROM sessions WHERE id = %s", (ids[1],))  # Session supprimée en plein flux
            pipeline.libere.set()
            return [t async for t in flux.trames]
        finally:
            await pool.close()

    restes = asyncio.run(scenario())
    assert [analyser(t.strip()) for t in restes] == [("erreur", {"type": "panne", "code": "SESSION_SUPPRIMEE"})]
    assert nb(banc.dsn, "messages") == 0 and nb(banc.dsn, "sessions") == 0  # ni upsert de Session, ni message ressuscité


def test_finalisation_est_un_update_conditionne_jamais_un_upsert(banc):
    proprietaire, sid, q, a = semer(banc)
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("DELETE FROM sessions WHERE id = %s", (sid,))

    async def finaliser():
        async with await psycopg.AsyncConnection.connect(banc.dsn_app, row_factory=dict_row, autocommit=True) as c:
            return await repository.finaliser_message_assistant(c, a, proprietaire, "ok", "texte")

    assert not asyncio.run(finaliser())  # story 6.1 : `Finalisation` (fausse si rien n'est écrit)
    assert nb(banc.dsn, "messages") == 0 and nb(banc.dsn, "sessions") == 0


# --------------------------------------------------------------------------- contrat


def test_contrat_sse_erreur_connexion_expiree_dans_le_fichier_versionne():
    racine = json.loads(
        (__import__("pathlib").Path(__file__).resolve().parents[1] / "contrats" / "evenements-sse.schema.json").read_text(
            encoding="utf-8"
        )
    )
    codes = racine["$defs"]["ErreurEvenement"]["properties"]["code"]["enum"]
    assert {"COMPTE_DESACTIVE", "SESSION_SUPPRIMEE", "CONNEXION_EXPIREE", "FOURNISSEUR_IA_INDISPONIBLE"} <= set(codes)
    assert racine["x-version-contrat"] == "1"  # ajout compatible : la version du contrat ne change pas
