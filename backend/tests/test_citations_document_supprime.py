"""Story 3.14 (backend) : « Document supprimé » dans les sources de l'historique.

Suite « suppression complète » (AR-67 (3)), partie citations. Aucun appel réseau : faux `Embedder`, `Retriever`, `LLMClient` ;
vraie base Postgres, requêtes de l'application par le rôle applicatif.
"""

import ast
import asyncio
import re
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.modules.documents import repository as documents_repository
from app.modules.documents import service as documents_service
from app.modules.sessions import service as sessions_service
from tests.fakes.retriever_faux import passage
from tests.test_citations import (  # noqa: F401  (fixtures réutilisées)
    QUESTION,
    TEXTE_LONG,
    _avec_connexion,
    banc_citations,
    lire,
    lire_messages_http,
    semer_passages,
    sources_en_base,
)
from tests.test_image_page import decor, est_introuvable, obtenir  # noqa: F401
from tests.test_profil_auth import auth, base_migree, cle_ec, cle_rsa, claims, construire  # noqa: F401
from tests.test_recherche_generation import fabrique_reelle  # noqa: F401
from tests.test_roles import ADMIN, jeton_github  # noqa: F401
from tests.test_sessions_questions import banc, creer, envoyer, fabrique, messages  # noqa: F401
from tests.test_recherche_generation import evenements_http

RACINE = Path(__file__).resolve().parents[1]


async def _transaction_2(connexion, document_id):
    """Transaction 2 de la story 2.8 (connexion applicative en autocommit, comme dans `test_citations`)."""
    async with connexion.transaction():
        await documents_service.supprimer_donnees_du_document(connexion, document_id)


def supprimer_document(banc, document_id, ligne_documents=False):
    _avec_connexion(banc.dsn_app, lambda c: _transaction_2(c, document_id))
    if ligne_documents:
        with psycopg.connect(banc.dsn, autocommit=True) as c:
            c.execute("DELETE FROM documents WHERE id = %s", (document_id,))


def message_ok(banc, session_id):
    return next(m for m in lire_messages_http(banc, session_id) if m["role"] == "assistant" and m["statut"] == "ok")


# --------------------------------------------------------------------------- purge des citations


def test_citations_conservees_references_nulles_et_etat_document_supprime(decor):
    banc = decor()
    avant = message_ok(banc, banc.session_id)
    assert [s["etat"] for s in avant["sources"]] == ["disponible", "disponible"]
    supprimer_document(banc, banc.doc1)  # transaction 2 seule : la ligne `documents` existe encore (Storage non purgé)
    lignes = sources_en_base(banc.dsn, banc.session_id)
    assert [(l[0], l[1], l[2], l[3], l[4], l[5]) for l in lignes] == [
        (1, "cours", "Cours de réseaux 1", "p. 1", None, None),  # ligne, ordre, nom et page conservés ; références nulles
        (3, "visuel", "Cours de réseaux 3", "p. 3, Schéma réseau", banc.passages[2].passage_id, banc.doc3),
    ]
    apres = message_ok(banc, banc.session_id)
    supprimee, intacte = apres["sources"]
    assert supprimee["etat"] == "document_supprime" and supprimee["id"] == avant["sources"][0]["id"]
    assert supprimee["titre"] == "Cours de réseaux 1" and supprimee["page_ou_section"] == "p. 1"
    assert supprimee["extrait"] is None and supprimee["description_page"] is None and supprimee["image_disponible"] is False
    assert supprimee["partiel"] is False and supprimee["matiere"] is None
    assert intacte == avant["sources"][1]  # l'autre Source (autre Document) est inchangée
    # réponse inchangée : texte, marqueurs, statut, décision
    for champ in ("contenu", "statut", "decision", "issue", "id"):
        assert apres[champ] == avant[champ]
    assert "[1]" in apres["contenu"] and "[3]" in apres["contenu"]


def test_image_de_page_404_pour_une_source_document_supprime(decor):
    banc = decor()
    source_1, source_3 = banc.sources[1]["id"], banc.sources[3]["id"]
    assert obtenir(banc, banc.session_id, source_1).status_code == 200
    supprimer_document(banc, banc.doc1)  # avant même la purge Storage : l'objet existe encore dans le faux Storage
    est_introuvable(obtenir(banc, banc.session_id, source_1))
    assert obtenir(banc, banc.session_id, source_3).status_code == 200


def test_source_web_et_autres_sources_inchangees(decor):
    banc = decor()
    avant = message_ok(banc, banc.session_id)["sources"][1]
    supprimer_document(banc, banc.doc1, ligne_documents=True)
    assert message_ok(banc, banc.session_id)["sources"][1] == avant


def test_purge_idempotente_et_ligne_documents_supprimee_ensuite(decor):
    banc = decor()
    supprimer_document(banc, banc.doc1)
    supprimer_document(banc, banc.doc1, ligne_documents=True)  # rejeu (balayage) puis suppression de la ligne
    assert message_ok(banc, banc.session_id)["sources"][0]["etat"] == "document_supprime"
    assert [l[4:6] for l in sources_en_base(banc.dsn, banc.session_id)][0] == (None, None)


def test_sources_d_un_message_retiree_restent_masquees_et_sont_purgees(decor):
    banc = decor()
    with psycopg.connect(banc.dsn, autocommit=True) as admin:
        question = admin.execute("SELECT id FROM messages WHERE session_id = %s AND role = 'utilisateur'", (banc.session_id,)).fetchone()[0]
        retiree = admin.execute(
            "INSERT INTO messages (session_id, role, contenu, statut, message_utilisateur_id, decision, issue) "
            "VALUES (%s, 'assistant', '', 'retiree', %s, 'cours', 'ok') RETURNING id",
            (banc.session_id, question),
        ).fetchone()[0]
        admin.execute(
            "INSERT INTO sources_citees (message_id, ordre, type, nom_document, page_ou_section, passage_id, document_id, "
            "extrait_debut, extrait_fin) VALUES (%s, 1, 'cours', 'Doc', 'p. 1', %s, %s, 0, 10)",
            (retiree, banc.passages[0].passage_id, banc.doc1),
        )
    supprimer_document(banc, banc.doc1)
    items = lire_messages_http(banc, banc.session_id)
    assert next(m for m in items if m["id"] == str(retiree))["sources"] == []  # toujours masquées
    ligne = lire(banc.dsn, "SELECT nom_document, passage_id, document_id FROM sources_citees WHERE message_id = %s", (retiree,))
    assert ligne == [("Doc", None, None)]  # conservée, références purgées


# --------------------------------------------------------------------------- transaction 2 atomique


def test_purge_dans_la_meme_transaction_que_les_passages_et_avant_eux(decor, monkeypatch):
    banc = decor()
    appels = []
    vraie_purge = sessions_service.purger_citations_document
    vraie_passages = documents_repository.supprimer_tous_les_passages

    async def purge(document_id, transaction):
        appels.append(("citations", document_id, transaction, transaction.info.transaction_status.name))
        return await vraie_purge(document_id, transaction)

    async def passages(connexion, document_id):
        appels.append(("passages", document_id, connexion, connexion.info.transaction_status.name))
        return await vraie_passages(connexion, document_id)

    monkeypatch.setattr(sessions_service, "purger_citations_document", purge)
    monkeypatch.setattr(documents_repository, "supprimer_tous_les_passages", passages)
    supprimer_document(banc, banc.doc1)
    assert [a[0] for a in appels] == ["citations", "passages"]
    assert appels[0][1] == appels[1][1] == banc.doc1
    assert appels[0][2] is appels[1][2]  # même connexion : unité de travail partagée, aucune transaction propre
    assert appels[0][3] == "INTRANS"  # déjà dans la transaction ouverte par l'appelant


def test_rollback_complet_si_la_purge_des_passages_echoue(decor, monkeypatch):
    banc = decor()
    avant = lire(banc.dsn, "SELECT id, ordre, nom_document, page_ou_section, passage_id, document_id FROM sources_citees ORDER BY ordre")

    async def en_panne(connexion, document_id):
        raise psycopg.OperationalError("purge impossible")

    monkeypatch.setattr(documents_repository, "supprimer_tous_les_passages", en_panne)
    with pytest.raises(psycopg.OperationalError):
        supprimer_document(banc, banc.doc1)
    assert lire(banc.dsn, "SELECT id, ordre, nom_document, page_ou_section, passage_id, document_id FROM sources_citees ORDER BY ordre") == avant
    assert lire(banc.dsn, "SELECT count(*) FROM passages WHERE document_id = %s", (banc.doc1,))[0][0] == 1
    assert message_ok(banc, banc.session_id)["sources"][0]["etat"] == "disponible"


def test_rollback_si_la_purge_des_citations_echoue_aucun_passage_supprime(decor, monkeypatch):
    banc = decor()

    async def en_panne(document_id, transaction):
        raise psycopg.OperationalError("citations impossibles")

    monkeypatch.setattr(sessions_service, "purger_citations_document", en_panne)
    with pytest.raises(psycopg.OperationalError):
        supprimer_document(banc, banc.doc1)
    assert lire(banc.dsn, "SELECT count(*) FROM passages WHERE document_id = %s", (banc.doc1,))[0][0] == 1
    assert lire(banc.dsn, "SELECT count(*) FROM indexation WHERE document_id = %s", (banc.doc1,))[0][0] == 1


# --------------------------------------------------------------------------- suppression pendant une génération


def test_source_dont_le_document_passe_en_suppression_est_lue_comme_supprimee(banc_citations):
    """Lecture : `document_id` non nul mais Document `suppression_en_cours` (la transaction 2 n'a pas encore purgé)."""
    banc = banc_citations()
    session_id = creer(banc)
    evenements_http(envoyer(banc, session_id, QUESTION))
    with psycopg.connect(banc.dsn, autocommit=True) as c:  # transaction 1 passée, transaction 2 pas encore
        c.execute("UPDATE documents SET etat = 'suppression_en_cours' WHERE id = %s", (banc.passages[0].document_id,))
    lignes = sources_en_base(banc.dsn, session_id)
    assert lignes[0][5] == banc.passages[0].document_id  # références encore non nulles
    sources = lire_messages_http(banc, session_id)[1]["sources"]
    assert sources[0]["etat"] == "document_supprime" and sources[0]["titre"] == "Cours de réseaux 1"
    assert sources[0]["extrait"] is None and sources[0]["image_disponible"] is False and sources[0]["description_page"] is None
    assert sources[1]["etat"] == "disponible" and sources[1]["extrait"] is not None
    supprimer_document(banc, banc.passages[0].document_id)  # le balayage rejoue la transaction 2 : idempotent
    assert sources_en_base(banc.dsn, session_id)[0][4:6] == (None, None)
    assert lire_messages_http(banc, session_id)[1]["sources"][0]["etat"] == "document_supprime"


def test_ecriture_apres_la_transaction_2_ne_viole_pas_la_cle_etrangere(banc_citations):
    """Course : la transaction 2 (passages supprimés) est validée avant l'écriture des Sources de la finalisation."""
    banc = banc_citations()
    doc = banc.passages[0].document_id
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute("UPDATE documents SET etat = 'suppression_en_cours' WHERE id = %s", (doc,))
        c.execute("DELETE FROM passages WHERE document_id = %s", (doc,))
    session_id = creer(banc)
    evenements = evenements_http(envoyer(banc, session_id, QUESTION))
    assert evenements[-1][0] == "fin" and "sources" in [n for n, _ in evenements]  # aucune panne, réponse non dégradée
    lignes = sources_en_base(banc.dsn, session_id)
    assert [(l[0], l[2], l[3], l[4], l[5]) for l in lignes][0] == (1, "Cours de réseaux 1", "p. 1", None, None)
    assert lignes[0][6] is not None and lignes[0][7] > lignes[0][6]  # intervalle d'extrait conservé, sans texte
    sources = lire_messages_http(banc, session_id)[1]["sources"]
    assert sources[0]["etat"] == "document_supprime" and sources[0]["extrait"] is None
    assert sources[1]["etat"] == "disponible" and sources[1]["extrait"] is not None  # autre Document inchangé
    assert "[1]" in messages(banc.dsn, session_id)[1][1]


# --------------------------------------------------------------------------- distinctions et non-réattribution


def test_passage_disparu_document_existant_reste_disponible_distinct_de_document_supprime(decor):
    banc = decor()
    with psycopg.connect(banc.dsn, autocommit=True) as c:  # réindexation : passage supprimé, Document toujours actif
        c.execute("DELETE FROM passages WHERE id = %s", (banc.passages[0].passage_id,))
    perdue = message_ok(banc, banc.session_id)["sources"][0]
    assert perdue["etat"] == "disponible" and perdue["extrait"] is None and perdue["titre"] == "Cours de réseaux 1"
    assert perdue["image_disponible"] is True  # l'image de page reste servie
    assert sources_en_base(banc.dsn, banc.session_id)[0][4:6] == (None, banc.doc1)  # document_id conservé
    supprimer_document(banc, banc.doc1)
    assert message_ok(banc, banc.session_id)["sources"][0]["etat"] == "document_supprime"


def test_document_reimporte_jamais_reattribue_et_nouvelle_question_cite_le_nouveau(decor):
    banc = decor()
    supprimer_document(banc, banc.doc1, ligne_documents=True)
    nouveau = passage(11, TEXTE_LONG, nom_document="Cours de réseaux 1")  # même nom, nouveaux identifiants
    semer_passages(banc.dsn, [nouveau])
    banc.retriever.passages = [nouveau, banc.passages[1]]
    assert message_ok(banc, banc.session_id)["sources"][0]["etat"] == "document_supprime"
    assert sources_en_base(banc.dsn, banc.session_id)[0][4:6] == (None, None)
    evenements_http(envoyer(banc, banc.session_id, "Et le routeur ?"))
    messages_ok = [m for m in lire_messages_http(banc, banc.session_id) if m["role"] == "assistant" and m["sources"]]
    assert len(messages_ok) == 2
    ancien, recent = messages_ok[0]["sources"], messages_ok[1]["sources"]
    assert ancien[0]["etat"] == "document_supprime"  # toujours supprimé : aucune réattribution
    assert recent[0]["etat"] == "disponible" and recent[0]["extrait"] is not None
    with psycopg.connect(banc.dsn) as c:
        ids = {r[0] for r in c.execute("SELECT document_id FROM sources_citees WHERE document_id IS NOT NULL").fetchall()}
    assert nouveau.document_id in ids and banc.doc1 not in ids


def test_la_base_interdit_la_reattribution_et_limite_les_droits_de_colonne(decor):
    banc = decor()
    supprimer_document(banc, banc.doc1)  # source 1 : références nulles ; source 3 : références non nulles

    async def essayer(c, sql, params=None):
        try:
            await c.execute(sql, params)
        except psycopg.Error as exc:
            return type(exc)
        return None

    async def tenter(c):
        return {
            "reattribution_document": await essayer(c, "UPDATE sources_citees SET document_id = %s WHERE ordre = 1", (banc.doc3,)),
            "reattribution_passage": await essayer(
                c, "UPDATE sources_citees SET passage_id = %s WHERE ordre = 1", (banc.passages[2].passage_id,)
            ),
            "autre_valeur": await essayer(c, "UPDATE sources_citees SET document_id = %s WHERE ordre = 3", (banc.doc1,)),
            "nom": await essayer(c, "UPDATE sources_citees SET nom_document = 'autre' WHERE ordre = 3"),
            "mise_a_null": await essayer(c, "UPDATE sources_citees SET passage_id = NULL, document_id = NULL WHERE ordre = 3"),
        }

    resultats = _avec_connexion(banc.dsn_app, tenter)
    assert resultats["reattribution_document"] is psycopg.errors.IntegrityConstraintViolation
    assert resultats["reattribution_passage"] is psycopg.errors.IntegrityConstraintViolation
    assert resultats["autre_valeur"] is psycopg.errors.IntegrityConstraintViolation  # non nul vers un autre non nul
    assert resultats["nom"] is psycopg.errors.InsufficientPrivilege  # hors des deux colonnes accordées
    assert resultats["mise_a_null"] is None  # la seule écriture permise : perdre les références
    with psycopg.connect(banc.dsn, autocommit=True) as admin:  # même le propriétaire : trigger de non-réattribution
        with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
            admin.execute("UPDATE sources_citees SET document_id = %s WHERE ordre = 1", (banc.doc3,))
        admin.execute("UPDATE sources_citees SET nom_document = 'renommé par la maintenance' WHERE ordre = 1")  # autorisé


def test_page_seule_pour_une_source_supprimee_section_conservee_en_base(decor):
    banc = decor()
    supprimer_document(banc, banc.doc3)  # source 3 : « p. 3, Schéma réseau »
    source = message_ok(banc, banc.session_id)["sources"][1]
    assert source["etat"] == "document_supprime" and source["page_ou_section"] == "p. 3"  # sans le libellé de section
    assert sources_en_base(banc.dsn, banc.session_id)[1][3] == "p. 3, Schéma réseau"  # stocké inchangé
    assert message_ok(banc, banc.session_id)["sources"][0]["page_ou_section"] == "p. 1"


def test_suppression_complete_par_poser_suppression_rejouee(decor):
    """Chemin réel de `DELETE /admin/documents/{id}` : transactions 1 et 2 par `poser_suppression`, puis rejeu."""
    banc = decor()

    async def scenario():
        async with AsyncConnectionPool(banc.dsn_app, kwargs={"row_factory": dict_row}, open=False) as pool:
            await pool.open()
            await documents_service.poser_suppression(pool, banc.doc1)
            avant_rejeu = sources_en_base(banc.dsn, banc.session_id)[0]
            await documents_service.poser_suppression(pool, banc.doc1)  # DELETE répété : transaction 2 rejouée
            return avant_rejeu

    avant_rejeu = asyncio.run(scenario())
    assert avant_rejeu[4:6] == (None, None)  # purgées dès la transaction 2, ligne `documents` toujours présente
    assert lire(banc.dsn, "SELECT etat FROM documents WHERE id = %s", (banc.doc1,)) == [("suppression_en_cours",)]
    assert sources_en_base(banc.dsn, banc.session_id)[0][4:6] == (None, None)
    assert message_ok(banc, banc.session_id)["sources"][0]["etat"] == "document_supprime"


def test_migration_0016_droit_update_colonne(base_migree):
    dsn, _ = base_migree
    assert ("0016",) in lire(dsn, "SELECT version FROM schema_migrations ORDER BY 1")
    colonnes = lire(
        dsn,
        "SELECT column_name FROM information_schema.column_privileges WHERE table_name = 'sources_citees' "
        "AND grantee = 'ragsco_app' AND privilege_type = 'UPDATE' ORDER BY 1",
    )
    assert colonnes == [("document_id",), ("passage_id",)]


# --------------------------------------------------------------------------- frontières de modules


def _imports(chemin: Path) -> set[str]:
    arbre = ast.parse(chemin.read_text(encoding="utf-8"))
    noms: set[str] = set()
    for noeud in ast.walk(arbre):
        if isinstance(noeud, ast.ImportFrom):
            noms.add(noeud.module or "")
            noms.update(f"{noeud.module}.{a.name}" for a in noeud.names)
        elif isinstance(noeud, ast.Import):
            noms.update(a.name for a in noeud.names)
    return noms


def test_aucun_import_interdit_entre_sessions_et_documents():
    sessions = list((RACINE / "app/modules/sessions").glob("*.py"))
    documents = list((RACINE / "app/modules/documents").glob("*.py"))
    for fichier in sessions:
        assert "app.modules.documents.repository" not in _imports(fichier), fichier.name
    for fichier in documents:
        assert "app.modules.sessions.repository" not in _imports(fichier), fichier.name
    importeurs = [f.name for f in documents if "app.modules.sessions.service" in _imports(f)]
    assert importeurs == ["service.py"]


@pytest.mark.parametrize(
    "ordre",
    [
        ("app.modules.documents.service", "app.modules.sessions.service"),
        ("app.modules.sessions.service", "app.modules.documents.service"),
        ("app.modules.sessions.service",),
        ("app.modules.documents.service",),
    ],
)
def test_import_sans_cycle_dans_un_interpreteur_neuf_dans_les_deux_ordres(ordre):
    code = "; ".join(f"import {m}" for m in ordre)
    r = subprocess.run([sys.executable, "-c", code], cwd=RACINE, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


ECRITURE_SOURCES = re.compile(
    r"\b(?:insert\s+into|update|delete\s+from)\s+sources_citees\b|\btruncate\s+(?:table\s+)?sources_citees\b",
    re.IGNORECASE,
)


def test_seul_sessions_repository_ecrit_sources_citees():
    """Analyse insensible à la casse et multi-lignes de tout `app/` : aucune écriture de `sources_citees` hors du repository."""
    ecrivains = sorted(
        str(f.relative_to(RACINE / "app")).replace("\\", "/")
        for f in (RACINE / "app").rglob("*.py")
        if ECRITURE_SOURCES.search(f.read_text(encoding="utf-8"))
    )
    assert ecrivains == ["modules/sessions/repository.py"]
    assert ECRITURE_SOURCES.search("update\n   SOURCES_CITEES set x") and ECRITURE_SOURCES.search("DELETE  FROM sources_citees")
