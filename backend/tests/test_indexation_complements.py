"""Story 2.3 (compléments de revue) : délai total réel, plafond de tentatives, validation de configuration,
assainissement et bornage des passages, vecteurs invalides, version de `vector`, schéma `extensions`, defusedxml."""

import asyncio
import logging
import math
import threading
import time
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from app.migrate import appliquer_migrations
from app.modules.documents import decoupage
from app.modules.documents.indexation import Indexeur
from tests.fakes.document_parser_faux import FauxDocumentParser
from tests.fakes.embedder_faux import FauxEmbedder
from tests.fakes.llm_client_faux import FauxLLMClient
from tests.fakes.page_renderer_faux import FauxPageRenderer
from tests.fakes.file_storage_faux import FauxFileStorage
from tests.test_indexation import (  # noqa: F401  (fixtures et aides réutilisées)
    _document_proprietaire,
    banc,
    creer_document,
    etat,
    executer,
    indexer,
    inserer_passage_ancien,
    passage_en_base,
    texte_page,
)
from tests.test_profil_auth import base_migree, cle_ec, cle_rsa, construire, lire  # noqa: F401

# --------------------------------------------------------------------------- délai total réel

DELAI_COURT = dict(
    INDEXATION_DELAI_BASE_SECONDES=0.2,
    INDEXATION_DELAI_PAR_PAGE_SECONDES=0,
    INDEXATION_BATTEMENT_SECONDES=0.05,
)


def _aucun_battement_en_vie():
    return [t for t in asyncio.all_tasks() if "_battre" in repr(t)] == []


def test_appel_bloquant_du_parseur_ne_garde_pas_le_creneau(banc):
    banc.parseur.pages = ["des mots"]
    banc.parseur.bloquer = threading.Event()  # `ouvrir` ne rend jamais la main (dans un fil)
    document_id = creer_document(banc)

    async def scenario(indexeur, pool):
        try:
            await asyncio.wait_for(indexeur.traiter_file(), 10)
        finally:
            banc.parseur.bloquer.set()  # libère le fil avant la fermeture de la boucle
        assert _aucun_battement_en_vie()  # battement arrêté au dépassement

    executer(banc, scenario, **DELAI_COURT)
    assert etat(banc, document_id)[:3] == ("echec", 1, "INDEXATION_DELAI_DEPASSE")
    assert etat(banc, document_id)[5] == 0


def test_appel_bloquant_de_l_embedder_ne_garde_pas_le_creneau(banc):
    banc.parseur.pages = ["des mots"]
    document_id = creer_document(banc)
    suivant = creer_document(banc)

    async def jamais():
        await asyncio.sleep(3600)

    banc.embedder.avant_appel = jamais

    async def scenario(indexeur, pool):
        await asyncio.wait_for(indexeur.traiter_file(), 10)
        banc.embedder.avant_appel = None  # le créneau est libre : le Document suivant est traité

    executer(banc, scenario, **DELAI_COURT)
    assert etat(banc, document_id)[:3] == ("echec", 1, "INDEXATION_DELAI_DEPASSE")
    assert etat(banc, document_id)[5] == 0
    assert etat(banc, suivant)[0] == "echec"  # même panne pour le suivant, mais il a bien été pris


# --------------------------------------------------------------------------- plafond de tentatives


def _perime(banc, tentative):
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute(
            "UPDATE indexation SET statut = 'en_cours', tentative = %s, "
            "dernier_battement = now() - interval '10 minutes'",
            (tentative,),
        )


def test_reprise_plafonnee_puis_echec_erreur_interne(banc):
    document_id = creer_document(banc)
    inserer_passage_ancien(banc, document_id, 1)
    inserer_passage_ancien(banc, document_id, 2)
    suites = []

    async def scenario(indexeur, pool):
        for tentative in (1, 2, 3):  # un fichier qui plante à chaque essai : battement périmé à chaque fois
            _perime(banc, tentative)
            await indexeur.reprendre()
            suites.append(etat(banc, document_id)[:3])
        await indexeur.balayer()  # rien à relancer

    executer(banc, scenario, INDEXATION_AUTOMATIQUE="true")
    assert suites == [("en_attente", 1, None), ("en_attente", 2, None), ("echec", 3, "ERREUR_INTERNE")]
    statut, _, _, fin, _, nb_passages = etat(banc, document_id)
    assert fin is True and nb_passages == 0  # passages supprimés dans la même transaction


def test_plafond_de_tentatives_configurable(banc):
    document_id = creer_document(banc)

    async def scenario(indexeur, pool):
        _perime(banc, 1)
        await indexeur.reprendre()

    executer(banc, scenario, INDEXATION_TENTATIVES_MAX=1)
    assert etat(banc, document_id)[:3] == ("echec", 1, "ERREUR_INTERNE")


def test_plafond_ignore_les_documents_non_actifs(banc):
    document_id = creer_document(banc, etat="suppression_en_cours")

    async def scenario(indexeur, pool):
        _perime(banc, 3)
        await indexeur.reprendre()

    executer(banc, scenario)
    assert etat(banc, document_id)[:2] == ("en_cours", 3)


# --------------------------------------------------------------------------- validation de configuration


def test_dimension_d_embedding_exactement_1536(faire_settings):
    assert faire_settings(EMBEDDING_DIMENSION=1536).embedding_dimension == 1536
    for valeur in (1024, 1, 3072):
        with pytest.raises(ValueError, match="EMBEDDING_DIMENSION"):
            faire_settings(EMBEDDING_DIMENSION=valeur)
    assert faire_settings().indexation_tentatives_max == 3


def test_battement_perime_strictement_superieur_a_deux_battements(faire_settings):
    for perime in (30, 59, 60):
        with pytest.raises(ValueError, match="INDEXATION_BATTEMENT_PERIME_SECONDES"):
            faire_settings(INDEXATION_BATTEMENT_SECONDES=30, INDEXATION_BATTEMENT_PERIME_SECONDES=perime)
    reglages = faire_settings(INDEXATION_BATTEMENT_SECONDES=30, INDEXATION_BATTEMENT_PERIME_SECONDES=61)
    assert reglages.indexation_battement_perime_secondes == 61


# --------------------------------------------------------------------------- assainissement et bornage


def test_assainir_retire_nul_et_substituts_isoles():
    assert decoupage.assainir("a\x00b\ud800c\udfffd") == "abcd"
    assert decoupage.assainir("é à 中文") == "é à 中文"


def test_pipeline_accepte_un_texte_avec_nul_et_substitut_isole(banc):
    banc.parseur.pages = ["avant\x00 milieu\ud800 apres"]
    document_id = creer_document(banc)
    indexer(banc)
    assert etat(banc, document_id)[:3] == ("termine", 1, None)
    assert [ligne[1] for ligne in passage_en_base(banc, document_id) if ligne[2] == "texte"] == [
        "avant milieu apres"
    ]


def test_decoupage_borne_les_jetons_geants():
    dense = "a" * 15000  # un seul « jeton » de 15 000 caractères
    passages = decoupage.decouper(dense, 500, 50, 6000)
    assert [len(p) for p in passages] == [6000, 6000, 3000] and "".join(passages) == dense
    mixte = "début " + "b" * 7000 + " fin"
    passages = decoupage.decouper(mixte, 500, 50, 6000)
    assert all(len(p) <= 6000 for p in passages) and "".join(passages) == mixte
    assert decoupage.decouper("court", 500, 50) == ["court"]
    with pytest.raises(ValueError):
        decoupage.decouper("a", 5, 0, 0)


def test_pipeline_borne_la_longueur_des_passages_envoyes_a_l_embedder(banc):
    banc.parseur.pages = ["x" * 15000, "denses" + "y" * 9000 + " fin"]
    document_id = creer_document(banc)
    indexer(banc)
    assert etat(banc, document_id)[:3] == ("termine", 1, None)
    envoyes = [t for lot in banc.embedder.appels for t in lot]
    assert envoyes and all(len(t) <= 6000 for t in envoyes)
    assert all(len(ligne[1]) <= 6000 for ligne in passage_en_base(banc, document_id))
    assert {ligne[0] for ligne in passage_en_base(banc, document_id)} == {1, 2}


def test_vecteurs_invalides_donnent_fournisseur_indisponible(banc):
    class EmbedderNaN(FauxEmbedder):
        async def vectoriser(self, textes):
            return [[math.nan] * self.dimension for _ in textes]

    banc.parseur.pages = ["des mots"]
    banc.embedder = EmbedderNaN()
    document_id = creer_document(banc)
    indexer(banc)
    assert etat(banc, document_id)[:3] == ("echec", 1, "FOURNISSEUR_IA_INDISPONIBLE")
    assert etat(banc, document_id)[5] == 0


# --------------------------------------------------------------------------- version de vector


def test_version_vector_journalisee_meme_sans_indexation_automatique(construire, base_migree, caplog):
    caplog.set_level(logging.INFO)
    construire()  # INDEXATION_AUTOMATIQUE=false (conftest)
    version = lire(base_migree[0], "select extversion from pg_extension where extname = 'vector'")[0][0]
    for _ in range(100):
        if any(getattr(r, "version_vector", None) == version for r in caplog.records):
            break
        time.sleep(0.05)
    assert any(getattr(r, "version_vector", None) == version for r in caplog.records)


def test_lecture_de_la_version_en_echec_n_est_pas_bloquante(faire_settings, caplog):
    class PoolMuet:
        def connection(self):
            raise RuntimeError("base muette")

    caplog.set_level(logging.INFO)
    indexeur = Indexeur(
        PoolMuet(), FauxFileStorage(), FauxDocumentParser(), FauxEmbedder(), FauxLLMClient(),
        FauxPageRenderer(), faire_settings()
    )
    asyncio.run(indexeur.journaliser_version_vector())  # ne lève rien
    assert any("illisible" in r.getMessage() for r in caplog.records)


# --------------------------------------------------------------------------- schéma `extensions` (Supabase)


def test_migration_0006_avec_schema_extensions_existant(base_vierge):
    with psycopg.connect(base_vierge, autocommit=True) as c:
        c.execute("CREATE SCHEMA extensions")
    appliquer_migrations(base_vierge)
    assert lire(
        base_vierge,
        "SELECT extnamespace::regnamespace::text FROM pg_extension WHERE extname = 'vector'",
    ) == [("extensions",)]
    assert lire(base_vierge, "SELECT has_schema_privilege('ragsco_app', 'extensions', 'USAGE')") == [(True,)]
    with psycopg.connect(base_vierge, autocommit=True) as c:
        c.execute("ALTER ROLE ragsco_app PASSWORD 'mot-de-passe-de-test'")
        document_id = _document_proprietaire(c)
    dsn_app = make_conninfo(base_vierge, user="ragsco_app", password="mot-de-passe-de-test")
    with psycopg.connect(dsn_app, autocommit=True) as c:
        c.execute(
            "INSERT INTO passages (document_id, modalite, page, texte, embedding, modele_embedding, "
            "dimension, tentative) VALUES (%s, 'texte', 1, 'texte', %s, 'm', 1536, 1)",
            (document_id, "[" + ",".join(["0.5"] * 1536) + "]"),
        )
        assert c.execute("SELECT page, texte FROM passages").fetchall() == [(1, "texte")]


# --------------------------------------------------------------------------- defusedxml


def test_defusedxml_protege_les_analyseurs_xml_de_la_bibliotheque_standard():
    import xml.dom.minidom
    import xml.etree.ElementTree as ElementTree

    import app.adapters.pypdf_parser  # noqa: F401  (l'import de l'adaptateur appelle defuse_stdlib)
    from defusedxml.common import DefusedXmlException

    externe = '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]><d>&x;</d>'
    expansion = (
        '<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;">'
        '<!ENTITY c "&b;&b;&b;&b;&b;&b;">]><l>&c;</l>'
    )
    for hostile in (externe, expansion):
        with pytest.raises(DefusedXmlException):
            xml.dom.minidom.parseString(hostile)
        with pytest.raises(DefusedXmlException):
            ElementTree.fromstring(hostile)
    assert xml.dom.minidom.parseString("<ok>bien</ok>").documentElement.tagName == "ok"
