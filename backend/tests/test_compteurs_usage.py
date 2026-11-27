"""Story 6.1 (backend) : compteurs d'usage anonymes (migration 0025, module `admin`, points d'insertion).

Aucun appel réseau : pipeline, petit modèle, retriever et recherche web sont des faux ; vraie base Postgres, requêtes de
l'application par le rôle applicatif. Les compteurs sont append-only, anonymes, écrits dans la transaction métier (sauf `erreur`).
"""

import asyncio
import inspect
import logging
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

from app.modules.admin import evenements, repository, service
from app.modules.admin.evenements import SENTINELLE, TYPES_EVENEMENT
from app.modules.sessions import service as sessions_service
from app.ports.llm_client import Classification
from tests.fakes.llm_client_faux import FauxLLMClient, sortie_classification
from app.ports.pipeline_reponse import EvenementSSE
from tests.fakes.pipeline_reponse_faux import PipelineFaux, evenements_simples
from tests.fakes.retriever_faux import FauxRetriever
from tests.test_citations import banc_citations, semer_passages  # noqa: F401
from tests.test_complement_web import TEXTE_MIXTE, banc_web  # noqa: F401
from tests.test_profil_auth import auth, base_migree, cle_ec, cle_rsa, construire, lire  # noqa: F401
from tests.test_recherche_generation import fabrique_reelle  # noqa: F401
from tests.test_roles import ADMIN, jeton_github  # noqa: F401
from tests.test_sessions_questions import EMAIL_ETUDIANT, URL, banc, creer, envoyer, fabrique, messages, profil_id  # noqa: F401

RACINE = Path(__file__).resolve().parents[1]
QUESTION = "Question secrete sur le routage dynamique ?"
HISTORIQUE = "/api/v1/me/sessions"
NIL = str(SENTINELLE)


# --------------------------------------------------------------------------- aides


def par_type(dsn) -> dict[str, int]:
    return {t: int(n) for t, n in lire(dsn, "SELECT type, sum(n) FROM compteurs_agreges GROUP BY type")}


def lignes(dsn) -> list[tuple]:
    return sorted(lire(dsn, "SELECT type, matiere_id::text, document_id::text, n FROM compteurs_agreges"))


def nb_questions(dsn, email=EMAIL_ETUDIANT):
    ligne = lire(
        dsn, "SELECT c.nb_questions FROM compteurs_profil c JOIN profils p ON p.id = c.profil_id WHERE p.email = %s", (email,)
    )
    return ligne[0][0] if ligne else None


def en_base(dsn_app, corps, *, transaction=True):
    async def scenario():
        async with await psycopg.AsyncConnection.connect(dsn_app, autocommit=True, row_factory=dict_row) as c:
            if not transaction:
                return await corps(c)
            async with c.transaction():
                return await corps(c)

    return asyncio.run(scenario())


# --------------------------------------------------------------------------- migration 0025


def test_migration_0025_tables_colonnes_contraintes_et_droits(base_migree):
    dsn, dsn_app = base_migree
    assert ("0025",) in lire(dsn, "SELECT version FROM schema_migrations ORDER BY 1")
    colonnes = lire(
        dsn,
        "SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
        "WHERE table_name = 'compteurs_agreges' ORDER BY ordinal_position",
    )
    assert colonnes == [
        ("jour_utc", "date", "NO", None),
        ("type", "text", "NO", None),
        ("matiere_id", "uuid", "NO", None),
        ("document_id", "uuid", "NO", None),
        ("n", "bigint", "NO", "0"),
    ]
    assert [c[0] for c in lire(dsn, "SELECT column_name FROM information_schema.columns WHERE table_name = 'compteurs_profil' ORDER BY ordinal_position")] == [
        "profil_id",
        "nb_questions",
    ]
    cle = lire(
        dsn,
        "SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey) "
        "WHERE i.indrelid = 'compteurs_agreges'::regclass AND i.indisprimary ORDER BY array_position(i.indkey::int[], a.attnum::int)",
    )
    assert [c[0] for c in cle] == ["jour_utc", "type", "matiere_id", "document_id"]
    # aucune clé étrangère sur `compteurs_agreges` ; `compteurs_profil` : profils, ON DELETE CASCADE seulement
    assert lire(dsn, "SELECT count(*) FROM pg_constraint WHERE conrelid = 'compteurs_agreges'::regclass AND contype = 'f'") == [(0,)]
    assert lire(dsn, "SELECT confrelid::regclass::text, confdeltype FROM pg_constraint WHERE conrelid = 'compteurs_profil'::regclass AND contype = 'f'") == [("profils", "c")]
    assert lire(dsn, "SELECT relrowsecurity FROM pg_class WHERE relname IN ('compteurs_agreges', 'compteurs_profil')") == [(True,), (True,)]
    # droits : SELECT, INSERT et UPDATE de la colonne du compteur ; jamais DELETE
    with psycopg.connect(dsn_app, autocommit=True) as c:
        c.execute("INSERT INTO compteurs_agreges (jour_utc, type, matiere_id, document_id, n) VALUES (current_date, 'erreur', %s, %s, 1)", (SENTINELLE, SENTINELLE))
        c.execute("UPDATE compteurs_agreges SET n = n + 1")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("DELETE FROM compteurs_agreges")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE compteurs_agreges SET type = 'question'")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("DELETE FROM compteurs_profil")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("UPDATE compteurs_profil SET profil_id = gen_random_uuid()")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("TRUNCATE compteurs_agreges")
    for role in ("anon", "authenticated"):
        if lire(dsn, "SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)):
            assert lire(dsn, "SELECT has_table_privilege(%s, 'compteurs_agreges', 'SELECT')", (role,)) == [(False,)]
            assert lire(dsn, "SELECT has_table_privilege(%s, 'compteurs_profil', 'SELECT')", (role,)) == [(False,)]


def test_check_du_type_est_l_enumeration_unique_et_n_est_jamais_negatif(base_migree):
    dsn, _ = base_migree
    definition = lire(dsn, "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'compteurs_agreges_type_valide'")[0][0]
    assert set(re.findall(r"'([a-z_]+)'::text", definition)) == set(TYPES_EVENEMENT)
    source = (RACINE / "migrations" / "0025_compteurs.sql").read_text(encoding="utf-8")
    assert set(re.findall(r"'([a-z_]+)'", source.split("type_valide CHECK (")[1].split(")")[0])) == set(TYPES_EVENEMENT)
    with psycopg.connect(dsn, autocommit=True) as c:
        for requete in (
            "INSERT INTO compteurs_agreges VALUES (current_date, 'inconnu', %s, %s, 1)",
            "INSERT INTO compteurs_agreges VALUES (current_date, 'erreur', %s, %s, -1)",
            "INSERT INTO compteurs_agreges VALUES (current_date, 'question', gen_random_uuid(), %s, 1)",  # matière hors type
            "INSERT INTO compteurs_agreges VALUES (current_date, 'question_matiere', %s, gen_random_uuid(), 1)",  # document hors type
        ):
            with pytest.raises(psycopg.errors.CheckViolation):
                c.execute(requete, (SENTINELLE, SENTINELLE)[: requete.count("%s")])


def test_aucune_colonne_d_identite_ni_de_texte(base_migree):
    dsn, _ = base_migree
    colonnes = {c[0] for c in lire(dsn, "SELECT column_name FROM information_schema.columns WHERE table_name = 'compteurs_agreges'")}
    assert colonnes == {"jour_utc", "type", "matiere_id", "document_id", "n"}
    assert not {c for c in colonnes if re.search(r"profil|session|message|email|texte|contenu|titre|ip", c)}
    types = {c[0] for c in lire(dsn, "SELECT data_type FROM information_schema.columns WHERE table_name = 'compteurs_profil'")}
    assert types == {"uuid", "bigint"}  # ni date ni texte : aucune chronologie par Étudiant


# --------------------------------------------------------------------------- service : validations, atomicité, append-only


@pytest.mark.parametrize(
    "type_evenement, champs",
    [
        ("inconnu", {}),
        ("question", {}),  # profil requis
        ("question", {"profil_id": uuid.uuid4(), "document_id": uuid.uuid4()}),
        ("session_creee", {"profil_id": uuid.uuid4()}),
        ("erreur", {"document_id": uuid.uuid4()}),
        ("erreur", {"matiere_id": uuid.uuid4()}),
        ("question_matiere", {}),  # matière requise
        ("question_matiere", {"matiere_id": uuid.uuid4(), "document_id": uuid.uuid4()}),
        ("document_cite", {}),  # document requis
        ("document_cite", {"document_id": uuid.uuid4(), "profil_id": uuid.uuid4()}),
    ],
)
def test_enregistrer_evenement_refuse_les_combinaisons_invalides_sans_rien_ecrire(base_migree, type_evenement, champs):
    dsn, dsn_app = base_migree

    async def corps(c):
        with pytest.raises(ValueError):
            await service.enregistrer_evenement(c, type_evenement, **champs)

    en_base(dsn_app, corps)
    assert lignes(dsn) == [] and lire(dsn, "SELECT count(*) FROM compteurs_profil") == [(0,)]


def test_signature_fermee_aucun_texte_libre_et_aucune_methode_de_decrement():
    assert list(inspect.signature(service.enregistrer_evenement).parameters) == [
        "unite_de_travail", "type_evenement", "matiere_id", "document_id", "profil_id",
    ]
    publiques = [n for n, f in {**vars(service), **vars(repository)}.items() if inspect.iscoroutinefunction(f) and not n.startswith("_")]
    # Stories 6.2 et 6.3 : `lister_etudiants`, `changer_acces` (service) et `totaux_questions` (lecture de `compteurs_profil`) s'ajoutent.
    assert sorted(publiques) == [
        "changer_acces", "classement_documents", "classement_matieres", "enregistrer_erreur", "enregistrer_evenement", "garde_fous",
        "incrementer_agrege", "incrementer_profil", "jours_de_reference", "lister_etudiants", "serie_par_jour", "statistiques",
        "tableau_de_bord", "totaux_par_type", "totaux_questions",
    ]  # fmt: skip  (stories 6.4 à 6.7 : lectures seules ; liste obsolète avant la story 8.1, mise à jour ici)
    code = "\n".join(
        (RACINE / "app" / "modules" / "admin" / f).read_text(encoding="utf-8") for f in ("service.py", "repository.py")
    )
    sql = "\n".join(re.findall(r'"(?:INSERT|UPDATE|SELECT|DELETE)[^"]*"', code))
    assert not re.search(r"DELETE|TRUNCATE|n - 1|nb_questions - 1|\bsessions\b|\bmessages\b|sources_citees", sql)
    # AR-3 : aucun import du repository d'un autre module ; seul le SERVICE de `auth` est importé (comptes, stories 6.2 et 6.3).
    imports_autres = re.findall(r"^(?:from|import) app\.modules\.(?!admin)[^\r\n]*", code, re.M)
    # Seuls les SERVICES `auth`, `documents` et `guardrails` sont importés (stories 6.2 à 6.7), jamais un repository.
    assert imports_autres == [
        "from app.modules.auth import service as auth_service",
        "from app.modules.documents import service as documents_service",
        "from app.modules.guardrails import service as guardrails_service",
    ]


def test_incrementation_atomique_100_envois_simultanes(base_migree):
    dsn, dsn_app = base_migree
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute("INSERT INTO profils (id, email) VALUES (gen_random_uuid(), 'a@example.com')")
    profil = lire(dsn, "SELECT id FROM profils")[0][0]
    matiere, document = uuid.uuid4(), uuid.uuid4()

    async def un_envoi(permis):
        async with permis:  # 100 envois, au plus 20 connexions ouvertes à la fois (limite de connexions du Postgres de test)
            async with await psycopg.AsyncConnection.connect(dsn_app, row_factory=dict_row) as c:
                async with c.transaction():
                    await service.enregistrer_evenement(c, "question", profil_id=profil)
                    await service.enregistrer_evenement(c, "document_cite", matiere_id=matiere, document_id=document)

    async def tous():
        permis = asyncio.Semaphore(20)
        await asyncio.gather(*[un_envoi(permis) for _ in range(100)])

    asyncio.run(tous())
    assert par_type(dsn) == {"question": 100, "document_cite": 100}
    assert lire(dsn, "SELECT n FROM compteurs_agreges WHERE type = 'document_cite' AND document_id = %s AND matiere_id = %s", (document, matiere)) == [(100,)]
    assert lire(dsn, "SELECT nb_questions FROM compteurs_profil") == [(100,)]
    assert lire(dsn, "SELECT count(*) FROM compteurs_agreges") == [(2,)]  # une seule ligne par clé (jour UTC courant)
    assert lire(dsn, "SELECT jour_utc = (now() AT TIME ZONE 'utc')::date FROM compteurs_agreges LIMIT 1") == [(True,)]


def test_transaction_annulee_compteur_annule(base_migree):
    dsn, dsn_app = base_migree

    async def corps():
        async with await psycopg.AsyncConnection.connect(dsn_app, row_factory=dict_row) as c:
            with pytest.raises(RuntimeError):
                async with c.transaction():
                    await service.enregistrer_evenement(c, "erreur")
                    raise RuntimeError("échec métier")

    asyncio.run(corps())
    assert lignes(dsn) == []


def test_suppression_d_un_profil_supprime_son_compteur_et_laisse_les_agreges(base_migree):
    dsn, dsn_app = base_migree
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute("INSERT INTO profils (id, email) VALUES (gen_random_uuid(), 'a@example.com')")
    profil = lire(dsn, "SELECT id FROM profils")[0][0]

    async def corps(c):
        await service.enregistrer_evenement(c, "question", profil_id=profil)

    en_base(dsn_app, corps)
    assert lire(dsn, "SELECT count(*) FROM compteurs_profil") == [(1,)]
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute("DELETE FROM profils WHERE id = %s", (profil,))
    assert lire(dsn, "SELECT count(*) FROM compteurs_profil") == [(0,)]
    assert par_type(dsn) == {"question": 1}


# --------------------------------------------------------------------------- `question` et `session_creee`


def test_question_et_session_creee_a_la_premiere_question_seulement(banc):
    sid = creer(banc)  # une Session vide n'est jamais comptée
    assert lignes(banc.dsn) == []
    assert envoyer(banc, sid, QUESTION).status_code == 200
    assert par_type(banc.dsn) == {"question": 1, "session_creee": 1} and nb_questions(banc.dsn) == 1
    assert envoyer(banc, sid, "Autre question ?").status_code == 200
    assert par_type(banc.dsn) == {"question": 2, "session_creee": 1} and nb_questions(banc.dsn) == 2
    envoyer(banc, creer(banc), "Troisième ?")
    assert par_type(banc.dsn) == {"question": 3, "session_creee": 2} and nb_questions(banc.dsn) == 3
    assert all(m == n == NIL for t, m, n, _ in lignes(banc.dsn))  # ni Matière ni Document


def test_rejeu_et_renvoyer_ne_comptent_pas(banc):
    sid = creer(banc)
    cmid = uuid.uuid4()
    banc.pipeline.evenements = [EvenementSSE("jeton", {"texte": "partiel"})]
    banc.pipeline.panne = RuntimeError("panne")
    envoyer(banc, sid, QUESTION, cmid=cmid)  # question comptée, panne comptée
    assert par_type(banc.dsn) == {"question": 1, "session_creee": 1, "erreur": 1}
    banc.pipeline.panne = None
    banc.pipeline.evenements = evenements_simples("Bonne", " réponse")
    assert envoyer(banc, sid, QUESTION, cmid=cmid).status_code == 200  # « Renvoyer » : même message utilisateur
    assert envoyer(banc, sid, QUESTION, cmid=cmid).status_code == 200  # rejeu de la Réponse ok
    assert par_type(banc.dsn) == {"question": 1, "session_creee": 1, "erreur": 1} and nb_questions(banc.dsn) == 1


def test_regeneration_ne_compte_pas(banc):
    sid = creer(banc)
    envoyer(banc, sid, QUESTION)
    avant = lignes(banc.dsn)
    mid = messages(banc.dsn, sid)[1][5]
    assert banc.client.post(f"{URL}/{sid}/messages/{mid}/regenerate", headers=banc.etudiant).status_code == 200
    assert lignes(banc.dsn) == avant and nb_questions(banc.dsn) == 1


def test_deux_post_simultanes_du_meme_client_message_id_une_seule_question(fabrique):
    banc = fabrique(PipelineFaux(delai=0.3))
    sid = creer(banc)
    cmid = uuid.uuid4()
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuts = sorted(f.result().status_code for f in [pool.submit(envoyer, banc, sid, QUESTION, cmid) for _ in range(2)])
    assert statuts[0] == 200
    assert par_type(banc.dsn) == {"question": 1, "session_creee": 1} and nb_questions(banc.dsn) == 1


def test_refus_pii_en_attente_et_limite_ne_comptent_rien(fabrique):
    banc = fabrique(LIMITE_QUESTIONS_PAR_MINUTE="2")
    sid = creer(banc)
    banc.pipeline.classification = Classification("injection", 3, False, "x")
    assert envoyer(banc, sid, QUESTION).status_code == 422
    banc.pipeline.classification = Classification("donnees_personnelles", 3, False, "x")
    assert envoyer(banc, sid, QUESTION).status_code == 422  # confirmation en attente
    assert lignes(banc.dsn) == [] and lire(banc.dsn, "SELECT count(*) FROM compteurs_profil") == [(0,)]
    banc.pipeline.classification = None
    assert envoyer(banc, sid, QUESTION).status_code == 429  # les deux tentatives refusées ont épuisé la limite
    assert lignes(banc.dsn) == [] and lire(banc.dsn, "SELECT count(*) FROM compteurs_profil") == [(0,)]


def test_transaction_metier_annulee_aucun_compteur_ni_message(base_migree, monkeypatch):
    dsn, dsn_app = base_migree
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute("INSERT INTO profils (id, email) VALUES (gen_random_uuid(), 'a@example.com')")
        profil = c.execute("SELECT id FROM profils").fetchone()[0]
        session = c.execute("INSERT INTO sessions (proprietaire_id) VALUES (%s) RETURNING id", (profil,)).fetchone()[0]
    reel = service.enregistrer_evenement

    async def en_echec_a_session_creee(c, type_evenement, *args, **kwargs):
        await reel(c, type_evenement, *args, **kwargs)
        if type_evenement == "session_creee":
            raise RuntimeError("échec après `question`")

    monkeypatch.setattr(service, "enregistrer_evenement", en_echec_a_session_creee)

    async def corps():
        async with await psycopg.AsyncConnection.connect(dsn_app, row_factory=dict_row) as c:
            with pytest.raises(RuntimeError):
                async with c.transaction():
                    await sessions_service.enregistrer_question(c, profil, session, uuid.uuid4(), QUESTION)

    asyncio.run(corps())
    assert lire(dsn, "SELECT count(*) FROM messages") == [(0,)] and lignes(dsn) == []
    assert lire(dsn, "SELECT count(*) FROM compteurs_profil") == [(0,)]


# --------------------------------------------------------------------------- `question_matiere` et `document_cite`


def test_une_ligne_par_matiere_et_par_document_distincts(banc_citations):
    banc = banc_citations(texte_modele=("Un routeur [1][1]. ", "Il choisit [3]. Encore [1]."))
    sid = creer(banc)
    assert envoyer(banc, sid, QUESTION).status_code == 200
    matiere = str(banc.passages[0].matiere_id)
    documents = sorted(str(banc.passages[i].document_id) for i in (0, 2))  # passage 1 (cours) et 3 (visuel) : même Matière
    assert lignes(banc.dsn) == sorted(
        [
            ("document_cite", matiere, documents[0], 1),
            ("document_cite", matiere, documents[1], 1),
            ("question", NIL, NIL, 1),
            ("question_matiere", matiere, NIL, 1),
            ("session_creee", NIL, NIL, 1),
        ]
    )
    # Une régénération (sa Réponse `ok` n'est pas la première) ne recompte rien.
    avant = lignes(banc.dsn)
    mid = messages(banc.dsn, sid)[1][5]
    assert banc.client.post(f"{URL}/{sid}/messages/{mid}/regenerate", headers=banc.etudiant).status_code == 200
    assert lignes(banc.dsn) == avant


def test_deux_matieres_deux_lignes_question_matiere(banc_citations):
    from tests.fakes.retriever_faux import passage

    passages = [passage(1), passage(2, matiere_id=uuid.UUID(int=5001), matiere="Systèmes")]
    banc = banc_citations(texte_modele=("A [1]. B [2].",), passages=passages)
    envoyer(banc, creer(banc), QUESTION)
    assert sorted(m for t, m, _, n in lignes(banc.dsn) if t == "question_matiere") == [str(uuid.UUID(int=5000)), str(uuid.UUID(int=5001))]
    assert sum(n for t, *_, n in lignes(banc.dsn) if t == "document_cite") == 2


def test_aucun_compteur_de_source_pour_une_source_web(banc_web):
    banc = banc_web([0, 0, 0], ["D'après le web, le routage choisit une route [2][1]."])
    envoyer(banc, creer(banc), QUESTION)
    assert par_type(banc.dsn) == {"question": 1, "session_creee": 1}


def test_aucun_compteur_de_source_pour_aucune_source_fiable(banc_web):
    from tests.fakes.web_search_faux import FauxWebSearch

    banc = banc_web([0, 0, 0], ["jamais"], web=FauxWebSearch([]))
    envoyer(banc, creer(banc), QUESTION)
    assert par_type(banc.dsn) == {"question": 1, "session_creee": 1}


def test_aucun_compteur_de_source_pour_une_reponse_retiree(banc_citations):
    # Aucune citation en décision `cours` (story 5.6) : Réponse retirée ; la question compte, pas les sources.
    banc = banc_citations(texte_modele=("Une réponse sans aucune citation.",))
    envoyer(banc, creer(banc), QUESTION)
    assert par_type(banc.dsn) == {"question": 1, "session_creee": 1}
    assert [m[2] for m in messages(banc.dsn, lire(banc.dsn, "SELECT id FROM sessions")[0][0])] == ["ok", "retiree"]


def test_decision_mixte_compte_les_sources_de_cours_seulement(banc_web):
    banc = banc_web([2, 0, 0], TEXTE_MIXTE)
    envoyer(banc, creer(banc), QUESTION)
    assert par_type(banc.dsn) == {"question": 1, "session_creee": 1, "question_matiere": 1, "document_cite": 1}


def test_ecriture_des_sources_en_echec_aucune_reponse_aucun_compteur_de_source(banc_citations, monkeypatch):
    banc = banc_citations()
    sid = creer(banc)
    from app.modules.sessions import repository as depot

    async def en_panne(*args, **kwargs):
        raise psycopg.OperationalError("base indisponible")

    monkeypatch.setattr(depot, "inserer_sources", en_panne)
    envoyer(banc, sid, QUESTION)
    assert par_type(banc.dsn) == {"question": 1, "session_creee": 1}  # la finalisation annulée n'a rien compté


def test_premiere_reponse_ok_calculee_dans_la_transaction(base_migree):
    dsn, dsn_app = base_migree
    with psycopg.connect(dsn, autocommit=True) as c:
        profil = c.execute("INSERT INTO profils (id, email) VALUES (gen_random_uuid(), 'a@example.com') RETURNING id").fetchone()[0]
        session = c.execute("INSERT INTO sessions (proprietaire_id) VALUES (%s) RETURNING id", (profil,)).fetchone()[0]
        question = c.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, client_message_id) VALUES (%s, 'utilisateur', 'q', 'ok', gen_random_uuid()) RETURNING id",
            (session,),
        ).fetchone()[0]
        reponses = [
            c.execute(
                "INSERT INTO messages (session_id, role, statut, message_utilisateur_id) VALUES (%s, 'assistant', 'en_generation', %s) RETURNING id",
                (session, question),
            ).fetchone()[0]
            for _ in range(3)
        ]

    async def corps(c):
        erreur = await sessions_service.finaliser_message(c, profil, reponses[0], "erreur", "")
        premiere = await sessions_service.finaliser_message(c, profil, reponses[1], "ok", "r1")
        seconde = await sessions_service.finaliser_message(c, profil, reponses[2], "ok", "r2")
        absente = await sessions_service.finaliser_message(c, profil, reponses[2], "ok", "r3")
        return erreur, premiere, seconde, absente

    erreur, premiere, seconde, absente = en_base(dsn_app, corps, transaction=False)
    assert (bool(erreur), erreur.premiere_reponse_ok) == (True, False)  # un statut `erreur` n'est pas une Réponse `ok`
    assert (bool(premiere), premiere.premiere_reponse_ok) == (True, True)
    assert (bool(seconde), seconde.premiere_reponse_ok) == (True, False)  # une autre Réponse `ok` existe déjà
    assert (bool(absente), absente.premiere_reponse_ok) == (False, False)  # déjà finalisée : rien d'écrit


# --------------------------------------------------------------------------- `erreur`


def test_une_panne_du_pipeline_un_compteur_erreur(banc):
    sid = creer(banc)
    banc.pipeline.evenements = [EvenementSSE("jeton", {"texte": "partiel"})]
    banc.pipeline.panne = RuntimeError("panne")
    envoyer(banc, sid, QUESTION)
    assert par_type(banc.dsn) == {"question": 1, "session_creee": 1, "erreur": 1}
    assert [m[2] for m in messages(banc.dsn, sid)] == ["ok", "erreur"]
    assert [m for t, m, d, _ in lignes(banc.dsn) if t == "erreur"] == [NIL]


def test_503_avant_le_flux_un_compteur_erreur_et_aucune_question(fabrique_reelle):
    llm = FauxLLMClient()
    llm.sorties_reecriture = ["pas du json"]
    banc = fabrique_reelle(llm=llm)
    reponse = envoyer(banc, creer(banc), QUESTION)
    assert reponse.status_code == 503 and reponse.json()["code"] == "FOURNISSEUR_IA_INDISPONIBLE"
    assert par_type(banc.dsn) == {"erreur": 1} and lire(banc.dsn, "SELECT count(*) FROM compteurs_profil") == [(0,)]


def test_refus_de_garde_fou_sans_compteur_avec_le_vrai_classifieur(fabrique_reelle):
    llm = FauxLLMClient()
    llm.sorties_reecriture = [sortie_classification("injection", 3)]
    banc = fabrique_reelle(llm=llm)
    assert envoyer(banc, creer(banc), QUESTION).status_code == 422
    assert lignes(banc.dsn) == []


def test_l_echec_d_ecriture_de_erreur_ne_change_ni_la_reponse_ni_les_messages(banc, monkeypatch, caplog):
    caplog.set_level(logging.ERROR)

    async def en_panne(*args, **kwargs):
        raise psycopg.OperationalError("base des compteurs indisponible")

    monkeypatch.setattr(repository, "incrementer_agrege", lambda c, t, *a: en_panne() if t == "erreur" else _reel(c, t, *a))
    sid = creer(banc)
    banc.pipeline.evenements = [EvenementSSE("jeton", {"texte": "partiel"})]
    banc.pipeline.panne = RuntimeError("panne")
    reponse = envoyer(banc, sid, QUESTION)
    assert reponse.status_code == 200 and "event: erreur" in reponse.text
    assert [m[2] for m in messages(banc.dsn, sid)] == ["ok", "erreur"]
    assert par_type(banc.dsn) == {"question": 1, "session_creee": 1}
    assert "Écriture du compteur d'erreurs en échec : OperationalError" in caplog.text
    assert "indisponible" not in caplog.text


_reel = repository.incrementer_agrege


# --------------------------------------------------------------------------- suppressions sans effet et non-fuite


def test_suppression_de_session_d_historique_et_de_document_sans_effet_sur_les_compteurs(banc_citations):
    banc = banc_citations()
    s1, s2 = creer(banc), creer(banc)
    envoyer(banc, s1, QUESTION)
    envoyer(banc, s2, QUESTION)
    avant = lignes(banc.dsn)
    assert nb_questions(banc.dsn) == 2 and any(t == "document_cite" for t, *_ in avant)
    assert banc.client.delete(f"{URL}/{s1}", headers=banc.etudiant).status_code == 204
    assert lignes(banc.dsn) == avant
    assert banc.client.request("DELETE", HISTORIQUE, headers=banc.etudiant).status_code == 200
    assert lire(banc.dsn, "SELECT count(*) FROM sessions") == [(0,)]
    assert lignes(banc.dsn) == avant and nb_questions(banc.dsn) == 2
    with psycopg.connect(banc.dsn, autocommit=True) as c:  # suppression du Document et de la Matière
        c.execute("DELETE FROM documents")
        c.execute("DELETE FROM matieres")
    assert lignes(banc.dsn) == avant


def test_non_fuite_ni_texte_ni_titre_ni_email_ni_identifiant_de_session_ou_de_message(banc_citations, caplog):
    caplog.set_level(logging.DEBUG)
    banc = banc_citations()
    sid = creer(banc)
    envoyer(banc, sid, QUESTION)
    envoyer(banc, sid, QUESTION + " bis")
    banc.client.get(f"{URL}/{sid}/messages", headers=banc.etudiant)
    ids = [str(i) for (i,) in lire(banc.dsn, "SELECT id FROM messages")] + [sid]
    cmids = [str(i) for (i,) in lire(banc.dsn, "SELECT client_message_id FROM messages WHERE client_message_id IS NOT NULL")]
    profil = str(profil_id(banc.dsn, EMAIL_ETUDIANT))
    contenu = repr(lire(banc.dsn, "SELECT * FROM compteurs_agreges")) + repr(lire(banc.dsn, "SELECT * FROM compteurs_profil"))
    # seul l'identifiant du profil apparaît, dans `compteurs_profil` (total à vie, sans date) : jamais dans `compteurs_agreges`
    assert profil in repr(lire(banc.dsn, "SELECT * FROM compteurs_profil")) and profil not in repr(lire(banc.dsn, "SELECT * FROM compteurs_agreges"))
    for interdit in ("secrete", "routage", EMAIL_ETUDIANT, "exemple.fr", *ids, *cmids):
        assert interdit not in contenu
    journaux = chr(10).join(r.getMessage() for r in caplog.records if r.name.startswith("app"))  # journaux de l application, pas ceux du client httpx
    for interdit in ("secrete", EMAIL_ETUDIANT, *ids, *cmids):
        assert interdit not in journaux


def test_enumeration_unique_miroir_du_check_et_du_module():
    assert evenements.TYPES_EVENEMENT == ("question", "question_matiere", "document_cite", "erreur", "session_creee")
    assert sessions_service.QUESTION == evenements.QUESTION and sessions_service.SESSION_CREEE == evenements.SESSION_CREEE
