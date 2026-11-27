"""Story 2.3 (backend) : migration 0006, découpage, tâche d'indexation, prise, reprise, balayage.

Aucun appel réseau : `FileStorage`, `DocumentParser` et `Embedder` sont remplacés par des faux. Les requêtes
de l'application passent par le rôle applicatif `ragsco_app` (droits minimaux, RLS) sur une vraie base
Postgres de test avec pgvector. La tâche et le balayage sont pilotés directement (horloge injectée).
"""

import asyncio
import logging
import shutil
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest

from app.core.deps import creer_pool
from app.migrate import DOSSIER_PAR_DEFAUT, ErreurMigration, appliquer_migrations
from app.modules.documents import decoupage, repository, service
from app.modules.documents.indexation import Indexeur
from app.modules.documents.service import chemin_original
from app.ports.file_storage import ErreurStockage
from tests.fakes.document_parser_faux import FauxDocumentParser
from tests.fakes.embedder_faux import FauxEmbedder, panne_fournisseur
from tests.fakes.file_storage_faux import FauxFileStorage
from tests.fakes.llm_client_faux import FauxLLMClient
from tests.fakes.page_renderer_faux import FauxPageRenderer
from tests.test_documents import CHAMPS, URL, pdf
from tests.test_profil_auth import (  # noqa: F401  (fixtures réutilisées)
    auth,
    base_migree,
    claims,
    cle_ec,
    cle_rsa,
    construire,
    lire,
)
from tests.test_roles import ADMIN, jeton_github

# Texte de page reconnaissable : sert à prouver qu'aucun texte de document n'atteint les journaux.
SECRET = "SECRETDUCOURS"


def texte_page(numero: int, mots: int = 30) -> str:
    return f"Page{numero} " + " ".join(f"mot{numero}x{k}" for k in range(mots))


# --------------------------------------------------------------------------- migration 0006


def test_migration_0006_extension_colonnes_index_rls_et_droits(base_vierge):
    with psycopg.connect(base_vierge, autocommit=True) as admin:
        for role in ("anon", "authenticated"):
            admin.execute(
                f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') "
                f"THEN CREATE ROLE {role} NOLOGIN; END IF; END $$"
            )
    appliquer_migrations(base_vierge)
    dsn = base_vierge
    version = lire(dsn, "select extversion from pg_extension where extname = 'vector'")
    assert len(version) == 1 and version[0][0]

    colonnes = {
        ligne[0]: (ligne[1], ligne[2])
        for ligne in lire(
            dsn,
            "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
            "WHERE table_name = 'passages'",
        )
    }
    assert colonnes == {
        "id": ("uuid", "NO"), "document_id": ("uuid", "NO"), "modalite": ("text", "NO"),
        "page": ("integer", "NO"), "section": ("text", "YES"), "texte": ("text", "NO"),
        "embedding": ("USER-DEFINED", "NO"), "modele_embedding": ("text", "NO"),
        "dimension": ("integer", "NO"), "tentative": ("integer", "NO"),
        "cree_le": ("timestamp with time zone", "NO"), "recherche": ("tsvector", "YES"),
        "quarantaine": ("boolean", "NO"),
    }  # fmt: skip
    assert lire(
        dsn,
        "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
        "WHERE attrelid = 'passages'::regclass AND attname = 'embedding'",
    ) == [("vector(1536)",)]
    assert lire(
        dsn,
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE (table_name, column_name) IN (('documents', 'nb_pages'), ('indexation', 'fin_le')) "
        "ORDER BY 1",
    ) == [("fin_le", "timestamp with time zone"), ("nb_pages", "integer")]

    index = dict(lire(dsn, "SELECT indexname, indexdef FROM pg_indexes WHERE tablename IN ('passages', 'indexation')"))
    assert "USING hnsw (embedding vector_cosine_ops)" in index["passages_embedding_hnsw"]
    assert "USING gin (recherche)" in index["passages_recherche_gin"]
    assert "(document_id, tentative)" in index["passages_document_tentative"]
    unique = index["indexation_une_seule_en_cours"]
    assert "UNIQUE" in unique and "(statut)" in unique and "'en_cours'" in unique

    assert lire(dsn, "SELECT relrowsecurity FROM pg_class WHERE relname = 'passages'") == [(True,)]
    assert lire(dsn, "SELECT DISTINCT unnest(roles)::text FROM pg_policies WHERE tablename = 'passages'") == [
        ("ragsco_app",)
    ]
    with psycopg.connect(dsn, autocommit=True) as c:
        for role in ("anon", "authenticated"):
            c.execute(f"SET ROLE {role}")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute("SELECT * FROM passages")
            c.execute("RESET ROLE")


def _document_proprietaire(c, statut="en_attente", **colonnes) -> uuid.UUID:
    matiere = c.execute(
        "INSERT INTO matieres (nom) VALUES ('Réseaux') ON CONFLICT DO NOTHING RETURNING id"
    ).fetchone() or c.execute("SELECT id FROM matieres").fetchone()
    document_id = c.execute(
        "INSERT INTO documents (nom, nom_fichier_origine, format, taille_octets, hash_sha256, matiere_id, "
        "categorie) VALUES ('n', 'f.pdf', 'pdf', 1, %s, %s, 'cours') RETURNING id",
        (uuid.uuid4().hex, matiere[0]),
    ).fetchone()[0]
    c.execute(
        "INSERT INTO indexation (document_id, statut, tentative, dernier_battement) "
        "VALUES (%s, %s, %s, %s)",
        (document_id, statut, colonnes.get("tentative", 0), colonnes.get("dernier_battement")),
    )
    return document_id


VECTEUR_SQL = "array_fill(0.5::real, ARRAY[1536])::vector"


def test_migration_0006_contraintes_et_droits_applicatifs(base_migree):
    dsn, dsn_app = base_migree
    with psycopg.connect(dsn, autocommit=True) as c:
        document_id = _document_proprietaire(c)

        def passage(**sur):
            valeurs = {"modalite": "'texte'", "page": "1", "texte": "'Les chats mangent des souris'",
                       "embedding": VECTEUR_SQL}  # fmt: skip
            valeurs.update(sur)
            return c.execute(
                "INSERT INTO passages (document_id, modalite, page, texte, embedding, modele_embedding, "
                f"dimension, tentative) VALUES (%s, {valeurs['modalite']}, {valeurs['page']}, "
                f"{valeurs['texte']}, {valeurs['embedding']}, 'm', 1536, 1)",
                (document_id,),
            )

        passage()
        passage(modalite="'visuel'")
        with pytest.raises(psycopg.errors.CheckViolation):
            passage(modalite="'audio'")
        with pytest.raises(psycopg.errors.CheckViolation):
            passage(page="0")
        with pytest.raises(psycopg.errors.NotNullViolation):
            passage(embedding="NULL")
        with pytest.raises(psycopg.errors.DataException):  # 3 dimensions au lieu de 1536
            passage(embedding="'[1,2,3]'::vector")
        # Colonne plein texte française générée : « chat » trouve « chats » (racinisation).
        assert c.execute(
            "SELECT count(*) FROM passages WHERE recherche @@ plainto_tsquery('french', 'chat souris')"
        ).fetchone()[0] == 2
        # Une seule indexation en cours (index unique partiel).
        c.execute("UPDATE indexation SET statut = 'en_cours'")
        second = _document_proprietaire(c, statut="en_attente")
        with pytest.raises(psycopg.errors.UniqueViolation):
            c.execute("UPDATE indexation SET statut = 'en_cours' WHERE document_id = %s", (second,))
        c.execute("DELETE FROM documents WHERE id = %s", (document_id,))  # cascade
        assert c.execute("SELECT count(*) FROM passages").fetchone()[0] == 0

    with psycopg.connect(dsn_app, autocommit=True) as c:
        doc = c.execute("SELECT id FROM documents").fetchone()[0]
        c.execute(
            "INSERT INTO passages (document_id, modalite, page, texte, embedding, modele_embedding, "
            f"dimension, tentative) VALUES (%s, 'texte', 1, 't', {VECTEUR_SQL}, 'm', 1536, 1)",
            (doc,),
        )
        assert c.execute("SELECT count(*) FROM passages").fetchone()[0] == 1
        c.execute("SELECT 1 FROM documents WHERE id = %s FOR SHARE", (doc,))
        c.execute("UPDATE documents SET nb_pages = 3 WHERE id = %s", (doc,))
        c.execute("UPDATE indexation SET statut = 'en_attente', tentative = 1, code_erreur = NULL, "
                  "dernier_battement = now(), fin_le = now()")  # fmt: skip
        c.execute("DELETE FROM passages")
        for requete in (
            "UPDATE passages SET page = 2",
            "TRUNCATE passages",
            "UPDATE documents SET hash_sha256 = 'x'",  # `nom` est modifiable depuis la 0009 (story 2.7a)
            "UPDATE indexation SET document_id = gen_random_uuid()",
            "CREATE TABLE intrus (id int)",
            "ALTER TABLE passages ADD COLUMN x int",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                c.execute(requete)


def test_migration_0006_echoue_explicitement_sans_extension_vector(base_vierge, tmp_path, monkeypatch, capsys):
    from app import migrate

    for nom in sorted(p.name for p in DOSSIER_PAR_DEFAUT.glob("000[1-5]_*.sql")):
        shutil.copy(DOSSIER_PAR_DEFAUT / nom, tmp_path)
    sql = (DOSSIER_PAR_DEFAUT / "0006_passages.sql").read_text(encoding="utf-8")
    sans_extension = sql.replace("WHERE name = 'vector'", "WHERE name = 'vecteur_inexistant'", 1)
    assert sans_extension != sql
    (tmp_path / "0006_passages.sql").write_text(sans_extension, encoding="utf-8")

    with pytest.raises(psycopg.errors.RaiseException, match="vector"):
        appliquer_migrations(base_vierge, tmp_path)
    # Rien n'est appliqué : ni version enregistrée, ni extension, ni table, ni colonne.
    assert lire(base_vierge, "SELECT version FROM schema_migrations ORDER BY 1")[-1] == ("0005",)
    assert lire(base_vierge, "SELECT count(*) FROM pg_extension WHERE extname = 'vector'") == [(0,)]
    assert lire(base_vierge, "SELECT to_regclass('passages') IS NULL") == [(True,)]
    assert lire(
        base_vierge,
        "SELECT count(*) FROM information_schema.columns WHERE column_name IN ('nb_pages', 'fin_le')",
    ) == [(0,)]

    # Ligne de commande : code de sortie non nul et message explicite.
    monkeypatch.setenv("DATABASE_URL_MIGRATIONS", base_vierge)
    original = migrate.appliquer_migrations
    monkeypatch.setattr(
        migrate, "appliquer_migrations", lambda dsn, delai_verrou: original(dsn, tmp_path, delai_verrou)
    )
    assert migrate.main() == 1
    erreur = capsys.readouterr().err
    assert "pgvector" in erreur and "indisponible" in erreur


def test_version_vector_lue_par_le_service(base_migree):
    _, dsn_app = base_migree

    async def lire_version():
        pool = creer_pool(dsn_app)
        await pool.open(wait=True)
        try:
            return await service.version_vector(pool)
        finally:
            await pool.close()

    attendue = lire(base_migree[0], "select extversion from pg_extension where extname = 'vector'")[0][0]
    assert asyncio.run(lire_version()) == attendue


# --------------------------------------------------------------------------- découpage par jetons


def test_decoupage_taille_et_recouvrement():
    texte = " ".join(f"m{i}" for i in range(100))  # 100 jetons
    passages = decoupage.decouper(texte, 20, 5)
    assert all(decoupage.compter_jetons(p) <= 20 for p in passages)
    assert [decoupage.compter_jetons(p) for p in passages[:-1]] == [20] * (len(passages) - 1)
    jetons = [p.split() for p in passages]
    for precedent, suivant in zip(jetons, jetons[1:]):
        assert suivant[:5] == precedent[-5:]  # recouvrement exact de 5 jetons
    # Tout le texte est couvert, dans l'ordre.
    assert jetons[0][0] == "m0" and jetons[-1][-1] == "m99"
    assert len(passages) == 7  # pas de 15 : débuts 0, 15, 30, 45, 60, 75 et 90 (le dernier atteint la fin)


def test_decoupage_cas_limites():
    assert decoupage.decouper("", 10, 2) == []
    assert decoupage.decouper(" \n\t ", 10, 2) == []
    assert decoupage.decouper("un deux trois", 10, 2) == ["un deux trois"]
    exact = " ".join(f"m{i}" for i in range(10))
    assert decoupage.decouper(exact, 10, 2) == [exact]  # pas de passage de seul recouvrement
    # La ponctuation compte comme un jeton, les espaces non ; le texte du passage est un extrait exact.
    assert decoupage.compter_jetons("Bonjour, le monde !") == 5
    assert decoupage.decouper("a  b,\n c", 2, 0) == ["a  b", ",\n c"]
    with pytest.raises(ValueError):
        decoupage.decouper("a b", 5, 5)


def test_recouvrement_doit_rester_inferieur_a_la_taille(faire_settings):
    with pytest.raises(ValueError, match="PASSAGE_RECOUVREMENT_JETONS"):
        faire_settings(PASSAGE_TAILLE_JETONS=50, PASSAGE_RECOUVREMENT_JETONS=50)
    reglages = faire_settings()
    assert (reglages.passage_taille_jetons, reglages.passage_recouvrement_jetons) == (500, 50)
    assert reglages.indexation_pages_max == 300
    assert reglages.embedding_dimension == 1536 and reglages.embedding_lot_taille >= 1


# --------------------------------------------------------------------------- banc de la tâche


class HorlogeFausse:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def banc(base_migree, faire_settings):
    dsn, dsn_app = base_migree
    return SimpleNamespace(
        dsn=dsn,
        dsn_app=dsn_app,
        stockage=FauxFileStorage(),
        parseur=FauxDocumentParser(),
        embedder=FauxEmbedder(),
        llm=FauxLLMClient(),
        rendeur=FauxPageRenderer(),
        horloge=HorlogeFausse(),
        faire_settings=faire_settings,
    )


def creer_document(banc, statut="en_attente", etat="actif", tentative=0, battement=None) -> uuid.UUID:
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        document_id = _document_proprietaire(c, statut=statut, tentative=tentative, dernier_battement=battement)
        if etat != "actif":
            c.execute("UPDATE documents SET etat = %s WHERE id = %s", (etat, document_id))
    banc.stockage.objets[chemin_original(document_id)] = pdf(str(document_id))
    return document_id


def executer(banc, scenario, **surcharges):
    """Exécute `scenario(indexeur, pool)` dans une boucle d'événements neuve, sur le rôle applicatif."""
    reglages = banc.faire_settings(**surcharges)

    async def principal():
        pool = creer_pool(banc.dsn_app)
        await pool.open(wait=True)
        try:
            indexeur = Indexeur(
                pool, banc.stockage, banc.parseur, banc.embedder, banc.llm, banc.rendeur, reglages, banc.horloge
            )
            return await scenario(indexeur, pool)
        finally:
            await pool.close()

    return asyncio.run(principal())


def indexer(banc, **surcharges):
    async def scenario(indexeur, _):
        await indexeur.traiter_file()

    executer(banc, scenario, **surcharges)


def etat(banc, document_id):
    """(statut, tentative, code_erreur, fin_le non nul, nb_pages, nombre de passages)."""
    ligne = lire(
        banc.dsn,
        "SELECT i.statut, i.tentative, i.code_erreur, i.fin_le IS NOT NULL, d.nb_pages, "
        "(SELECT count(*) FROM passages p WHERE p.document_id = d.id) "
        "FROM indexation i JOIN documents d ON d.id = i.document_id WHERE d.id = %s",
        (document_id,),
    )
    return ligne[0]


def passage_en_base(banc, document_id):
    return lire(
        banc.dsn,
        "SELECT page, texte, modalite, modele_embedding, dimension, tentative, vector_dims(embedding) "
        "FROM passages WHERE document_id = %s ORDER BY page, cree_le, texte",
        (document_id,),
    )


def inserer_passage_ancien(banc, document_id, tentative):
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        c.execute(
            "INSERT INTO passages (document_id, modalite, page, texte, embedding, modele_embedding, "
            f"dimension, tentative) VALUES (%s, 'texte', 1, 'ancien', {VECTEUR_SQL}, 'm', 1536, %s)",
            (document_id, tentative),
        )


# --------------------------------------------------------------------------- indexation nominale


def test_pdf_de_quarante_pages_dont_trente_huit_avec_texte(banc, caplog):
    caplog.set_level(logging.DEBUG)
    vides = {5, 17}
    banc.parseur.pages = ["" if n in vides else texte_page(n) + f" {SECRET}" for n in range(1, 41)]
    document_id = creer_document(banc)
    inserer_passage_ancien(banc, document_id, 0)  # reste d'une tentative antérieure
    inserer_passage_ancien(banc, document_id, 7)

    indexer(banc, PASSAGE_TAILLE_JETONS=20, PASSAGE_RECOUVREMENT_JETONS=5, EMBEDDING_LOT_TAILLE=16)

    statut, tentative, code, fin, nb_pages, nb_passages = etat(banc, document_id)
    assert (statut, tentative, code, fin, nb_pages) == ("termine", 1, None, True, 40)
    tout = passage_en_base(banc, document_id)
    assert len(tout) == nb_passages and nb_passages > 38
    lignes = [ligne for ligne in tout if ligne[2] == "texte"]  # le texte natif seul (la vision : story 2.5)
    assert {ligne[0] for ligne in lignes} == set(range(1, 41)) - vides  # pages vides : pas de passage texte
    assert {ligne[0] for ligne in tout if ligne[2] == "visuel"} == set(range(1, 41))  # vision sur TOUTES les pages
    for page, texte, modalite, modele, dimension, tentative_passage, dims in lignes:
        assert texte in banc.parseur.pages[page - 1]  # un passage appartient à UNE seule page
        assert decoupage.compter_jetons(texte) <= 20
        assert (modalite, modele, dimension, tentative_passage, dims) == ("texte", "modele-de-test", 1536, 1, 1536)
    assert "ancien" not in {ligne[1] for ligne in lignes}  # passages des autres tentatives supprimés
    assert all(len(lot) <= 16 for lot in banc.embedder.appels)
    assert banc.stockage.suppressions == [] and chemin_original(document_id) in banc.stockage.objets
    # Journaux : ni texte de document, ni nom de fichier.
    assert SECRET not in caplog.text and "f.pdf" not in caplog.text
    assert any(getattr(r, "nb_passages", None) == nb_passages for r in caplog.records)


def test_les_passages_ne_traversent_jamais_une_page(banc):
    # Chaque page a moins de jetons que la taille : un passage par page, jamais de fusion entre pages.
    banc.parseur.pages = ["alpha beta", "gamma delta", "epsilon"]
    document_id = creer_document(banc)
    indexer(banc, PASSAGE_TAILLE_JETONS=500)
    assert [(l[0], l[1]) for l in passage_en_base(banc, document_id) if l[2] == "texte"] == [
        (1, "alpha beta"), (2, "gamma delta"), (3, "epsilon"),
    ]  # fmt: skip


def test_file_enchainee_du_plus_ancien_au_plus_recent(banc):
    banc.parseur.pages = ["un texte"]
    premier, deuxieme, troisieme = creer_document(banc), creer_document(banc), creer_document(banc)
    with psycopg.connect(banc.dsn, autocommit=True) as c:  # force l'ordre d'import
        for decalage, identifiant in ((3, premier), (2, deuxieme), (1, troisieme)):
            c.execute(
                "UPDATE documents SET importe_le = now() - make_interval(hours => %s) WHERE id = %s",
                (decalage, identifiant),
            )
    ordre = []

    async def scenario(indexeur, pool):
        original = service.prendre_indexation

        async def espion(pool_, document_id):
            ordre.append(document_id)
            return await original(pool_, document_id)

        service.prendre_indexation = espion
        try:
            await indexeur.traiter_file()
        finally:
            service.prendre_indexation = original

    executer(banc, scenario)
    assert ordre == [premier, deuxieme, troisieme]
    assert [etat(banc, d)[0] for d in ordre] == ["termine"] * 3


# --------------------------------------------------------------------------- prises


def test_deux_prises_simultanees_une_seule_en_cours(banc):
    a, b = creer_document(banc), creer_document(banc)

    async def scenario(indexeur, pool):
        return await asyncio.gather(
            service.prendre_indexation(pool, a),
            service.prendre_indexation(pool, b),
            return_exceptions=True,
        )

    resultats = executer(banc, scenario)
    gagnants = [r for r in resultats if r == 1]
    perdants = [r for r in resultats if isinstance(r, repository.PriseConcurrente)]
    assert len(gagnants) == 1 and len(perdants) == 1
    statuts = sorted(lire(banc.dsn, "SELECT statut, tentative FROM indexation ORDER BY statut"))
    assert statuts == [("en_attente", 0), ("en_cours", 1)]  # la perdante n'a rien écrit


def test_deux_instances_ne_traitent_jamais_le_meme_document(banc):
    banc.parseur.pages = ["quelques mots de cours"]
    a, b = creer_document(banc), creer_document(banc)

    async def scenario(indexeur, pool):
        autre = Indexeur(
            pool, banc.stockage, banc.parseur, banc.embedder, banc.llm, banc.rendeur, indexeur._r, banc.horloge
        )
        await asyncio.gather(indexeur.traiter_file(), autre.traiter_file())
        await indexeur.traiter_file()  # la perdante laisse son Document : une seconde passe l'enchaîne

    executer(banc, scenario)
    assert etat(banc, a)[:2] == ("termine", 1) and etat(banc, b)[:2] == ("termine", 1)
    assert len(banc.embedder.appels) == 2  # une vectorisation par Document, jamais deux fois


def test_prise_sans_effet_si_le_document_n_est_plus_en_attente_ou_pas_actif(banc):
    termine = creer_document(banc, statut="termine", tentative=1)
    supprime = creer_document(banc, etat="suppression_en_cours")

    async def scenario(indexeur, pool):
        return [await service.prendre_indexation(pool, d) for d in (termine, supprime)]

    assert executer(banc, scenario) == [None, None]
    assert etat(banc, termine)[:2] == ("termine", 1) and etat(banc, supprime)[:2] == ("en_attente", 0)


def test_tentative_ancienne_sans_effet_via_le_service(banc):
    document_id = creer_document(banc)

    async def scenario(indexeur, pool):
        assert await service.prendre_indexation(pool, document_id) == 1
        # Reprise : repasse en attente puis nouvelle prise (tentative 2).
        with psycopg.connect(banc.dsn, autocommit=True) as c:
            c.execute("UPDATE indexation SET statut = 'en_attente'")
        assert await service.prendre_indexation(pool, document_id) == 2
        vecteur = [0.1] * 1536
        return [
            await service.battre(pool, document_id, 1),
            await service.enregistrer_nb_pages(pool, document_id, 1, 9),
            await service.ecrire_passages(pool, document_id, 1, "m", 1536, [(1, "t", vecteur)]),
            await service.terminer_indexation(pool, document_id, 1),
            await service.echouer_indexation(pool, document_id, 1, "ERREUR_INTERNE"),
        ]

    assert executer(banc, scenario) == [False] * 5
    assert etat(banc, document_id) == ("en_cours", 2, None, False, None, 0)


def test_tentative_depassee_pendant_la_vectorisation_n_ecrit_plus_rien(banc):
    banc.parseur.pages = ["des mots pour un passage"]
    document_id = creer_document(banc)

    async def reprise_concurrente():
        with psycopg.connect(banc.dsn, autocommit=True) as c:  # un balayage a repris le Document, puis un autre l'a repris
            c.execute("UPDATE indexation SET statut = 'en_cours', tentative = tentative + 1")

    banc.embedder.avant_appel = reprise_concurrente
    indexer(banc)
    # Aucune écriture de l'ancienne tentative : ni passage, ni fin, ni échec.
    assert etat(banc, document_id) == ("en_cours", 2, None, False, 1, 0)


def test_document_supprime_en_cours_arret_sans_rien_ecrire(banc):
    banc.parseur.pages = ["des mots pour un passage"]
    document_id = creer_document(banc)

    async def suppression():
        with psycopg.connect(banc.dsn, autocommit=True) as c:
            c.execute("UPDATE documents SET etat = 'suppression_en_cours'")

    banc.embedder.avant_appel = suppression
    indexer(banc)
    assert etat(banc, document_id) == ("en_cours", 1, None, False, 1, 0)
    assert banc.stockage.suppressions == []


# --------------------------------------------------------------------------- échecs codés


def _echec(banc, document_id, code):
    statut, _, code_en_base, fin, _, nb_passages = etat(banc, document_id)
    assert (statut, code_en_base, fin, nb_passages) == ("echec", code, True, 0)
    assert banc.stockage.suppressions == [] and chemin_original(document_id) in banc.stockage.objets


def test_pdf_scanne_aucun_texte(banc):
    banc.parseur.pages = ["", "   \n ", ""]
    banc.llm.descriptions = {1: "", 2: "   ", 3: ""}  # la vision ne trouve rien non plus (pages blanches)
    document_id = creer_document(banc)
    indexer(banc)
    _echec(banc, document_id, "AUCUN_TEXTE")
    assert etat(banc, document_id)[4] == 3 and banc.embedder.appels == []


def test_pdf_sans_page_aucun_texte(banc):
    banc.parseur.pages = []
    document_id = creer_document(banc)
    indexer(banc)
    _echec(banc, document_id, "AUCUN_TEXTE")


def test_pdf_illisible_a_l_ouverture(banc):
    banc.parseur.illisible = True
    document_id = creer_document(banc)
    indexer(banc)
    _echec(banc, document_id, "FICHIER_ILLISIBLE")
    assert etat(banc, document_id)[4] is None


def test_page_illisible_apres_des_passages_ecrits_les_supprime(banc):
    banc.parseur.pages = [texte_page(1), texte_page(2), texte_page(3)]
    banc.parseur.page_illisible = 3
    document_id = creer_document(banc)
    indexer(banc, PASSAGE_TAILLE_JETONS=10, PASSAGE_RECOUVREMENT_JETONS=0, EMBEDDING_LOT_TAILLE=1)
    assert len(banc.embedder.appels) >= 2  # des lots ont bien été vectorisés puis écrits
    _echec(banc, document_id, "FICHIER_ILLISIBLE")  # ... puis supprimés dans la transaction de l'échec


def test_nombre_de_pages_excede_avant_toute_vectorisation(banc):
    banc.parseur.pages = [texte_page(n) for n in range(1, 6)]
    document_id = creer_document(banc)
    indexer(banc, INDEXATION_PAGES_MAX=4)
    _echec(banc, document_id, "NOMBRE_PAGES_EXCEDE")
    assert banc.embedder.appels == []


@pytest.mark.matrice("indexation.embeddings_panne")
def test_embedder_indisponible_supprime_les_passages_deja_ecrits(banc):
    banc.parseur.pages = [texte_page(n) for n in range(1, 4)]
    banc.embedder.echec = panne_fournisseur()
    banc.embedder.echec_des = 3  # les deux lots de la page 1 passent (écrits), le troisième échoue
    document_id = creer_document(banc)
    indexer(banc, PASSAGE_TAILLE_JETONS=10, PASSAGE_RECOUVREMENT_JETONS=0, EMBEDDING_LOT_TAILLE=2)
    assert len(banc.embedder.appels) == 3
    _echec(banc, document_id, "FOURNISSEUR_IA_INDISPONIBLE")


def test_echec_supprime_les_passages_de_toutes_les_tentatives(banc):
    banc.parseur.pages = ["quelques mots"]
    banc.embedder.echec = panne_fournisseur()
    document_id = creer_document(banc, tentative=1)
    inserer_passage_ancien(banc, document_id, 1)  # écrit par une tentative précédente (reprise)
    inserer_passage_ancien(banc, document_id, 0)
    indexer(banc)  # tentative 2 : échec du fournisseur
    statut, tentative, code, _, _, nb_passages = etat(banc, document_id)
    assert (statut, tentative, code, nb_passages) == ("echec", 2, "FOURNISSEUR_IA_INDISPONIBLE", 0)


@pytest.mark.parametrize(
    ("avance", "attendu"), [(1599, "termine"), (1601, "echec")]
)  # 20 min + 10 s x 40 pages = 1 600 s
def test_delai_maximal_adapte_au_nombre_de_pages(banc, avance, attendu):
    banc.parseur.pages = [texte_page(n, 3) for n in range(1, 41)]
    document_id = creer_document(banc)

    avancee = []

    async def avancer_horloge():
        if not avancee:  # une seule avance d'horloge, au premier appel de vectorisation
            avancee.append(True)
            banc.horloge.t += avance

    banc.embedder.avant_appel = avancer_horloge
    indexer(banc, EMBEDDING_LOT_TAILLE=256, INDEXATION_DELAI_PAR_PAGE_SECONDES=10)  # la vectorisation se fait page par page (progression)
    if attendu == "termine":
        assert etat(banc, document_id)[:3] == ("termine", 1, None)
    else:
        _echec(banc, document_id, "INDEXATION_DELAI_DEPASSE")


def test_erreur_inattendue_message_tronque_sans_texte_du_document(banc, caplog):
    caplog.set_level(logging.DEBUG)
    banc.parseur.pages = [f"{SECRET} " + texte_page(1)]
    banc.embedder.echec = RuntimeError("Z" * 500)
    document_id = creer_document(banc)
    indexer(banc)
    _echec(banc, document_id, "ERREUR_INTERNE")
    messages = [r.getMessage() for r in caplog.records if "erreur interne" in r.getMessage()]
    assert len(messages) == 1 and "RuntimeError" in messages[0]
    assert "Z" * 300 not in messages[0] and len(messages[0]) < 400  # message d'exception tronqué
    assert SECRET not in caplog.text


def test_fichier_absent_du_stockage_fichier_illisible(banc):
    banc.parseur.pages = ["texte"]
    document_id = creer_document(banc)
    banc.stockage.objets.clear()
    indexer(banc)
    assert etat(banc, document_id)[:3] == ("echec", 1, "FICHIER_ILLISIBLE")
    assert len(banc.stockage.lectures) == 1  # absent : aucun nouvel essai


def test_stockage_indisponible_un_seul_nouvel_essai_puis_echec(banc):
    banc.parseur.pages = ["texte"]
    banc.stockage.pannes_lecture = 2
    document_id = creer_document(banc)
    indexer(banc)
    assert etat(banc, document_id)[:3] == ("echec", 1, "STOCKAGE_INDISPONIBLE")
    assert len(banc.stockage.lectures) == 2
    assert chemin_original(document_id) in banc.stockage.objets and banc.stockage.suppressions == []


def test_stockage_panne_passagere_le_nouvel_essai_reussit(banc):
    banc.parseur.pages = ["texte"]
    banc.stockage.pannes_lecture = 1
    document_id = creer_document(banc)
    indexer(banc)
    assert etat(banc, document_id)[:3] == ("termine", 1, None)
    assert len(banc.stockage.lectures) == 2


def test_panne_de_stockage_a_la_lecture(banc):
    banc.parseur.pages = ["texte"]
    banc.stockage.echec_lecture = ErreurStockage("panne")
    document_id = creer_document(banc)
    indexer(banc)
    assert etat(banc, document_id)[:3] == ("echec", 1, "ERREUR_INTERNE")


# --------------------------------------------------------------------------- battement, reprise, balayage


def test_battement_ecrit_pendant_la_vectorisation(banc):
    banc.parseur.pages = ["des mots"]
    document_id = creer_document(banc)
    vus = []

    def battement():
        return lire(banc.dsn, "SELECT dernier_battement FROM indexation")[0][0]

    async def lent():
        vus.append(battement())
        await asyncio.sleep(0.4)
        vus.append(battement())

    banc.embedder.avant_appel = lent
    indexer(banc, INDEXATION_BATTEMENT_SECONDES=0.05)
    assert vus[1] > vus[0]
    assert etat(banc, document_id)[0] == "termine"


@pytest.mark.matrice("indexation.reprise_apres_arret")
def test_reprise_battement_perime_non_actif_ignore_puis_relance(banc):
    banc.parseur.pages = ["un passage de cours"]
    document_id = creer_document(banc, statut="en_cours", tentative=1)
    inserer_passage_ancien(banc, document_id, 1)  # écrit par la tentative interrompue

    def regler(battement_sql, etat_sql="actif"):
        with psycopg.connect(banc.dsn, autocommit=True) as c:
            c.execute(
                f"UPDATE indexation SET dernier_battement = {battement_sql}, statut = 'en_cours'"
            )
            c.execute("UPDATE documents SET etat = %s", (etat_sql,))

    async def scenario(indexeur, pool):
        regler("now() - interval '4 minutes'")  # battement récent : rien ne bouge
        await indexeur.reprendre()
        assert etat(banc, document_id)[0] == "en_cours"
        regler("now() - interval '6 minutes'", "suppression_en_cours")  # périmé mais non actif : ignoré
        await indexeur.reprendre()
        assert etat(banc, document_id)[0] == "en_cours"
        regler("now() - interval '6 minutes'")  # périmé et actif : repasse en attente
        await indexeur.reprendre()
        assert etat(banc, document_id)[:2] == ("en_attente", 1)
        await indexeur.balayer()  # lance la file (indexation automatique active)
        await indexeur.attendre()

    executer(banc, scenario, INDEXATION_AUTOMATIQUE="true")
    statut, tentative, code, fin, _, _ = etat(banc, document_id)
    assert (statut, tentative, code, fin) == ("termine", 2, None, True)  # repart de zéro
    assert {ligne[5] for ligne in passage_en_base(banc, document_id)} == {2}  # ceux de la tentative 1 remplacés


def test_balayage_lance_les_en_attente_orphelins_une_seule_tache(banc):
    banc.parseur.pages = ["texte orphelin"]
    document_id = creer_document(banc)

    async def scenario(indexeur, pool):
        await indexeur.balayer()
        premiere = indexeur._tache
        indexeur.declencher()  # une tâche tourne déjà dans ce processus : aucune seconde tâche
        assert indexeur._tache is premiere
        await indexeur.attendre()

    executer(banc, scenario, INDEXATION_AUTOMATIQUE="true")
    assert etat(banc, document_id)[:2] == ("termine", 1)


def test_indexation_automatique_coupee_ne_lance_rien(banc):
    document_id = creer_document(banc)

    async def scenario(indexeur, pool):
        indexeur.declencher()
        indexeur.demarrer()
        await indexeur.balayer()
        assert indexeur._tache is None and indexeur._balayage is None

    executer(banc, scenario)  # INDEXATION_AUTOMATIQUE=false (conftest)
    assert etat(banc, document_id)[:2] == ("en_attente", 0)


# --------------------------------------------------------------------------- câblage de l'application


def importer_par_http(client, entetes, marqueur="cablage"):
    return client.post(
        URL,
        headers=entetes,
        data=CHAMPS,
        files={"fichier": ("Cours-Secret.pdf", pdf(marqueur), "application/pdf")},
    )


def test_import_lance_l_indexation_apres_le_201(construire, cle_ec, base_migree, caplog):
    caplog.set_level(logging.DEBUG)
    stockage, embedder = FauxFileStorage(), FauxEmbedder()
    parseur = FauxDocumentParser([texte_page(1), "", texte_page(3)])
    llm, rendeur = FauxLLMClient(), FauxPageRenderer()
    client, app = construire(
        ADMIN_EMAIL=ADMIN,
        INDEXATION_AUTOMATIQUE="true",
        INDEXATION_BALAYAGE_SECONDES="3600",
        app_kwargs={
            "file_storage": stockage,
            "document_parser": parseur,
            "embedder": embedder,
            "llm_client": llm,
            "page_renderer": rendeur,
        },
    )
    admin = auth(jeton_github(cle_ec))
    assert client.post("/api/v1/me", headers=admin).status_code == 201

    r = importer_par_http(client, admin)
    assert r.status_code == 201, r.text
    corps = r.json()
    assert set(corps) == {
        "id", "nom", "format", "taille_octets", "matiere", "categorie", "description",
        "importe_le", "contenu_suspect", "statut", "progression", "code_erreur",
    }  # fmt: skip
    assert corps["statut"] == "en_attente" and corps["contenu_suspect"] is False
    client.portal.call(app.state.indexeur.attendre)

    dsn = base_migree[0]
    assert lire(dsn, "SELECT statut, tentative, code_erreur FROM indexation") == [("termine", 1, None)]
    assert lire(dsn, "SELECT nb_pages FROM documents") == [(3,)]
    assert {p[0] for p in lire(dsn, "SELECT page FROM passages")} == {1, 2, 3}  # page 2 : passage visuel seul
    assert "Cours-Secret" not in caplog.text and "Page1" not in caplog.text


def test_import_refuse_ne_lance_aucune_indexation(construire, cle_ec, base_migree):
    parseur = FauxDocumentParser(["texte"])
    client, app = construire(
        ADMIN_EMAIL=ADMIN,
        INDEXATION_AUTOMATIQUE="true",
        app_kwargs={
            "file_storage": FauxFileStorage(),
            "document_parser": parseur,
            "embedder": FauxEmbedder(),
            "llm_client": FauxLLMClient(),
            "page_renderer": FauxPageRenderer(),
        },
    )
    admin = auth(jeton_github(cle_ec))
    client.post("/api/v1/me", headers=admin)
    r = client.post(URL, headers=admin, data=CHAMPS, files={"fichier": ("a.pdf", b"pas un pdf", "application/pdf")})
    assert r.status_code == 422
    assert app.state.indexeur._tache is None and parseur.ouvertures == 0


def test_demarrage_reprend_une_indexation_perimee_et_journalise_la_version(
    construire, cle_ec, base_migree, caplog
):
    caplog.set_level(logging.INFO)
    dsn, _ = base_migree
    stockage = FauxFileStorage()
    with psycopg.connect(dsn, autocommit=True) as c:
        document_id = _document_proprietaire(c, statut="en_cours", tentative=1)
        c.execute("UPDATE indexation SET dernier_battement = now() - interval '10 minutes'")
    stockage.objets[chemin_original(document_id)] = pdf("reprise")
    client, app = construire(
        ADMIN_EMAIL=ADMIN,
        INDEXATION_AUTOMATIQUE="true",
        INDEXATION_BALAYAGE_SECONDES="0.1",
        app_kwargs={
            "file_storage": stockage,
            "document_parser": FauxDocumentParser(["texte repris"]),
            "embedder": FauxEmbedder(),
            "llm_client": FauxLLMClient(),
            "page_renderer": FauxPageRenderer(),
        },
    )
    for _ in range(100):  # le balayage de démarrage tourne dans la boucle de l'application
        if lire(dsn, "SELECT statut FROM indexation") == [("termine",)]:
            break
        time.sleep(0.05)
    assert lire(dsn, "SELECT statut, tentative FROM indexation") == [("termine", 2)]
    version = lire(dsn, "select extversion from pg_extension where extname = 'vector'")[0][0]
    assert any(getattr(r, "version_vector", None) == version for r in caplog.records)
