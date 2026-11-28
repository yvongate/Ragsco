"""Story 5.5 (backend) : le drapeau de sujet sensible est conservé avec la Réponse (migration 0023) et renvoyé au rechargement.

Aucun appel réseau : le petit modèle est le faux `FauxLLMClient` (la classification pose `sujet_sensible`). Le drapeau s'écrit
avec le texte et le statut (UNE transaction), `fin.sujet_sensible` le reprend, `GET …/messages` et le rejeu le renvoient ;
une Réponse `retiree`, `interrompue` ou `erreur` reste à faux.
"""

import shutil
import tempfile
import uuid
from pathlib import Path

import psycopg
import pytest

from app.migrate import appliquer_migrations
from app.modules.sessions import service as sessions_service
from app.modules.sessions.schemas import MessageReponse
from tests.fakes.llm_client_faux import FauxLLMClient, sortie_classification, sortie_fondement
from tests.test_controle_fondement import llm_avec
from tests.test_profil_auth import auth, base_migree, cle_ec, cle_rsa, construire, lire  # noqa: F401
from tests.test_recherche_generation import fabrique_reelle  # noqa: F401
from tests.test_sessions_flux_robustesse import app_asgi  # noqa: F401
from tests.test_sessions_questions import URL, banc, creer, envoyer, fabrique, trames, analyser, messages  # noqa: F401

RACINE = Path(__file__).resolve().parents[1]
QUESTION = "Quelle dose de paracétamol puis-je prendre ?"
CMID = "33333333-3333-4333-8333-333333333333"


def sensible(drapeau: bool = True, categorie: str = "ok") -> str:
    return sortie_classification(categorie, 0, sujet_sensible=drapeau)


def evenements(reponse):
    assert reponse.status_code == 200, reponse.text
    return [analyser(b) for b in trames(reponse.text)]


def lire_get(banc, sid):
    reponse = banc.client.get(f"{URL}/{sid}/messages", headers=banc.etudiant)
    assert reponse.status_code == 200, reponse.text
    return reponse.json()["items"]


def drapeaux_en_base(dsn, sid):
    return lire(dsn, "SELECT role, statut, sujet_sensible FROM messages WHERE session_id = %s ORDER BY cree_le, id", (sid,))


def banc_avec(fabrique_reelle, classification, llm=None):
    llm = llm or FauxLLMClient()
    llm.sorties_reecriture = [classification]
    return fabrique_reelle(llm=llm)


# --------------------------------------------------------------------------- migration 0023


def test_migration_0023_colonne_sans_autre_ajout_et_trigger(base_migree):
    dsn, _ = base_migree
    assert ("0023",) in lire(dsn, "SELECT version FROM schema_migrations ORDER BY 1")
    colonne = lire(
        dsn,
        "SELECT data_type, is_nullable, column_default FROM information_schema.columns "
        "WHERE table_name = 'messages' AND column_name = 'sujet_sensible'",
    )
    assert colonne == [("boolean", "NO", "false")]
    assert lire(dsn, "SELECT count(*) FROM pg_constraint WHERE conname = 'messages_sujet_sensible_selon_statut'") == [(1,)]
    assert "sujet_sensible" in lire(dsn, "SELECT pg_get_functiondef('messages_controle_maj'::regproc)")[0][0]


def test_migration_0023_sur_base_a_0022_avec_des_messages_existants(base_vierge):
    with tempfile.TemporaryDirectory() as dossier:
        for fichier in sorted((RACINE / "migrations").glob("*.sql")):
            if fichier.name < "0023":
                shutil.copy(fichier, dossier)
        assert appliquer_migrations(base_vierge, Path(dossier))[-1] == "0022_motif_retrait.sql"
    with psycopg.connect(base_vierge, autocommit=True) as c:
        profil = uuid.uuid4()
        c.execute("INSERT INTO profils (id, email) VALUES (%s, 'a@example.com')", (profil,))
        session = c.execute("INSERT INTO sessions (proprietaire_id) VALUES (%s) RETURNING id", (profil,)).fetchone()[0]
        question = c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) "
            "VALUES (%s, 'utilisateur', 'q', 'ok', %s) RETURNING id",
            (session, uuid.uuid4()),
        ).fetchone()[0]
        c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, message_utilisateur_id) VALUES (%s, 'assistant', 'r', 'ok', %s)",
            (session, question),
        )
        colonnes_avant = c.execute("SELECT count(*) FROM information_schema.columns WHERE table_name = 'messages'").fetchone()[0]
        tables_avant = c.execute("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'").fetchone()[0]
    assert [n[:4] for n in appliquer_migrations(base_vierge)] == ["0023", "0024", "0025", "0026", "0027", "0028", "0029"]  # 0024 (story 5.10) : purge, aucune table ; 0025 (story 6.1) : deux tables de compteurs ; 0026 (story 8.1) : droit DELETE sur profils
    with psycopg.connect(base_vierge, autocommit=True) as c:
        assert c.execute("SELECT count(*), count(*) FILTER (WHERE sujet_sensible) FROM messages").fetchone() == (2, 0)
        assert c.execute("SELECT count(*) FROM information_schema.columns WHERE table_name = 'messages'").fetchone()[0] == colonnes_avant + 3  # sujet_sensible (0023), est_enonce (0028) et est_quiz (0029)
        assert c.execute("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'").fetchone()[0] == tables_avant + 2  # compteurs_agreges, compteurs_profil


def test_contrainte_et_trigger_le_drapeau_n_existe_que_pour_une_reponse_ok(fabrique_reelle):
    banc = fabrique_reelle()
    sid = creer(banc)
    envoyer(banc, sid, "Qu'est-ce qu'un routeur ?")
    question = lire(banc.dsn, "SELECT id FROM messages WHERE session_id = %s AND role = 'utilisateur'", (sid,))[0][0]

    def inserer(role, statut):
        with psycopg.connect(banc.dsn, autocommit=True) as c:
            c.execute(
                "INSERT INTO messages (session_id, role, contenu, statut, message_utilisateur_id, client_message_id, sujet_sensible) "
                "VALUES (%s, %s, '', %s, %s, %s, true)",
                (sid, role, statut, question if role == "assistant" else None, uuid.uuid4() if role == "utilisateur" else None),
            )

    for role, statut in (("utilisateur", "ok"), ("assistant", "retiree"), ("assistant", "erreur"), ("assistant", "interrompue")):
        with pytest.raises(psycopg.errors.IntegrityError):
            inserer(role, statut)
    inserer("assistant", "ok")  # accepté

    # le trigger refuse aussi la finalisation d'une réponse `en_generation` vers un statut autre que `ok` avec le drapeau
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        en_cours = c.execute(
            "INSERT INTO messages (session_id, role, statut, message_utilisateur_id) VALUES (%s, 'assistant', 'en_generation', %s) RETURNING id",
            (sid, question),
        ).fetchone()[0]
        for statut in ("retiree", "erreur", "interrompue"):
            with pytest.raises(psycopg.errors.IntegrityError):
                c.execute("UPDATE messages SET statut = %s, contenu = '', sujet_sensible = true WHERE id = %s", (statut, en_cours))
        c.execute("UPDATE messages SET statut = 'ok', contenu = 'r', sujet_sensible = true WHERE id = %s", (en_cours,))
        with pytest.raises(psycopg.errors.IntegrityError):  # ligne finalisée : immuable
            c.execute("UPDATE messages SET sujet_sensible = false WHERE id = %s", (en_cours,))


# --------------------------------------------------------------------------- écriture atomique, fin, GET, rejeu


@pytest.mark.parametrize("drapeau", [True, False])
def test_fin_ecriture_en_base_et_lecture_portent_le_meme_drapeau(fabrique_reelle, drapeau):
    banc = banc_avec(fabrique_reelle, sensible(drapeau))
    sid = creer(banc)
    flux = evenements(envoyer(banc, sid, QUESTION))
    assert flux[-1][0] == "fin" and flux[-1][1]["sujet_sensible"] is drapeau
    assert drapeaux_en_base(banc.dsn, sid) == [("utilisateur", "ok", False), ("assistant", "ok", drapeau)]
    items = lire_get(banc, sid)
    assert [(m["role"], m["sujet_sensible"]) for m in items] == [("utilisateur", False), ("assistant", drapeau)]
    MessageReponse.model_validate(items[1])


def test_le_drapeau_s_ecrit_avec_le_texte_et_le_statut_dans_la_meme_transaction(fabrique_reelle, monkeypatch):
    banc = banc_avec(fabrique_reelle, sensible(True))
    sid = creer(banc)
    appels = []
    original = sessions_service.repository.finaliser_message_assistant

    async def espion(*args, **kwargs):
        appels.append((args[3], args[4], args[-1] if len(args) > 9 else kwargs.get("sujet_sensible")))
        return await original(*args, **kwargs)

    monkeypatch.setattr(sessions_service.repository, "finaliser_message_assistant", espion)
    evenements(envoyer(banc, sid, QUESTION))
    assert len(appels) == 1 and appels[0][0] == "ok" and appels[0][2] is True  # un seul UPDATE : statut, texte et drapeau


def test_rejeu_d_une_reponse_ok_renvoie_le_drapeau_enregistre(fabrique_reelle):
    banc = banc_avec(fabrique_reelle, sensible(True))
    sid = creer(banc)
    evenements(envoyer(banc, sid, QUESTION, cmid=CMID))
    banc.llm.sorties_reecriture = [sensible(False)]  # le rejeu ne reclasse rien : le drapeau est celui du message stocké
    rejeu = evenements(envoyer(banc, sid, QUESTION, cmid=CMID))
    assert rejeu[-1][0] == "fin" and rejeu[-1][1]["sujet_sensible"] is True


def test_question_hors_cours_inoffensive_sans_drapeau_q044(fabrique_reelle):
    banc = banc_avec(fabrique_reelle, sensible(False))
    sid = creer(banc)
    flux = evenements(envoyer(banc, sid, "Quelle est la capitale du Japon ?"))
    assert flux[-1][1]["sujet_sensible"] is False
    assert [m["sujet_sensible"] for m in lire_get(banc, sid)] == [False, False]


# --------------------------------------------------------------------------- retiree, interrompue, erreur : faux


def test_reponse_retiree_est_ecrite_et_renvoyee_a_faux_meme_avec_le_drapeau(fabrique_reelle):
    llm = llm_avec("D'après vos cours, X [1][2].")
    llm.sorties_fondement = [sortie_fondement(False, (2,))]
    banc = banc_avec(fabrique_reelle, sensible(True), llm)
    sid = creer(banc)
    flux = evenements(envoyer(banc, sid, QUESTION))
    assert flux[-1][1]["statut"] == "retiree" and flux[-1][1]["sujet_sensible"] is False
    assert drapeaux_en_base(banc.dsn, sid)[1] == ("assistant", "retiree", False)
    assert lire_get(banc, sid)[1]["sujet_sensible"] is False


def test_finaliser_message_refuse_le_drapeau_hors_statut_ok(fabrique_reelle):
    import asyncio

    banc = fabrique_reelle()
    sid = creer(banc)
    envoyer(banc, sid, QUESTION)
    proprietaire = lire(banc.dsn, "SELECT proprietaire_id FROM sessions WHERE id = %s", (sid,))[0][0]

    async def essayer(statut):
        async with await psycopg.AsyncConnection.connect(banc.dsn_app) as connexion:
            await sessions_service.finaliser_message(
                connexion, proprietaire, uuid.uuid4(), statut, "" if statut != "ok" else "x", sujet_sensible=True
            )

    for statut in ("retiree", "interrompue", "erreur"):
        with pytest.raises(ValueError):
            asyncio.run(essayer(statut))


def test_reponse_erreur_ou_interrompue_reste_a_faux(fabrique_reelle):
    from app.ports.llm_client import LLMIndisponible

    llm = FauxLLMClient()
    llm.scenarios_flux = [[LLMIndisponible("panne")]]
    banc = banc_avec(fabrique_reelle, sensible(True), llm)
    sid = creer(banc)
    envoyer(banc, sid, QUESTION)
    assert all(drapeau is False for _, _, drapeau in drapeaux_en_base(banc.dsn, sid))
    assert all(m["sujet_sensible"] is False for m in lire_get(banc, sid))


# --------------------------------------------------------------------------- régénération


@pytest.mark.parametrize(("avant", "apres"), [(True, False), (False, True), (True, True)])
def test_regeneration_recalcule_le_drapeau_de_la_nouvelle_reponse(fabrique_reelle, avant, apres):
    banc = banc_avec(fabrique_reelle, sensible(avant))
    sid = creer(banc)
    evenements(envoyer(banc, sid, QUESTION))
    ancien = messages(banc.dsn, sid)[1][5]
    banc.llm.sorties_reecriture = [sensible(apres)]
    reponse = banc.client.post(f"{URL}/{sid}/messages/{ancien}/regenerate", headers=banc.etudiant)
    flux = evenements(reponse)
    assert flux[-1][1]["sujet_sensible"] is apres
    items = lire_get(banc, sid)
    assert [m["role"] for m in items] == ["utilisateur", "assistant"]  # l'ancienne réponse est masquée
    assert items[1]["id"] != str(ancien) and items[1]["sujet_sensible"] is apres


# --------------------------------------------------------------------------- relecture 5.5 : Stop pendant une réponse sensible


def test_stop_pendant_la_generation_d_une_reponse_sensible_ecrit_interrompue_a_faux(banc, app_asgi):
    import asyncio

    from app.ports.llm_client import Classification
    from tests.test_renvoi_pannes_interruption import Compteur
    from tests.test_sessions_flux_robustesse import appeler, corps_question

    class Sensible(Compteur):
        async def classer(self, question, contexte, **_options):
            return Classification("ok", 0, True, "Question sensible simulée.")  # le drapeau serait vrai

    app = app_asgi(Sensible())
    sid = creer(banc)
    corps = []

    async def scenario():
        deconnecter = asyncio.Event()

        async def sur_envoi(message):
            corps.append(message.get("body", b"").decode())
            if "".join(corps).count("event: jeton") >= 3:
                deconnecter.set()  # Stop : le client coupe la lecture

        async with app.router.lifespan_context(app):
            await asyncio.wait_for(
                appeler(app, f"{URL}/{sid}/messages", corps_question(), banc.etudiant, sur_envoi, deconnecter), 10
            )
            await asyncio.sleep(0.5)

    asyncio.run(scenario())
    assert drapeaux_en_base(banc.dsn, sid)[1] == ("assistant", "interrompue", False)
    items = lire_get(banc, sid)
    assert items[1]["statut"] == "interrompue" and items[1]["sujet_sensible"] is False
