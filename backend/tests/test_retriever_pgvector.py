"""Story 3.2 : contrat du `Retriever` pgvector sur une vraie base de test (AD-31), fusion RRF, scans itératifs HNSW.

Le jeu de passages couvre chaque cas exclu : Document `suppression_en_cours`, indexation `en_attente`, `en_cours`,
`echec`, ancienne tentative, passage en quarantaine, autre modèle d'embedding. Aucun ne doit être renvoyé, par aucune
des deux requêtes (vectorielle ET plein texte).
"""

import asyncio
import dataclasses
import logging
import uuid

import psycopg
import pytest
from psycopg.rows import dict_row

from app.adapters.pgvector import retriever as module_retriever
from app.adapters.pgvector.fusion import fusionner_rrf
from app.adapters.pgvector.retriever import (
    _PLEIN_TEXTE,
    _VECTORIELLE,
    PgvectorRetriever,
    lire_version,
    prend_en_charge_scans_iteratifs,
)
from app.core.deps import creer_pool
from app.ports.retriever import RechercheIndisponible
from tests.test_profil_auth import base_migree  # noqa: F401  (fixture réutilisée)

MODELE = "modele-courant"
DIMENSION = 1536


def vec(*composantes: tuple[int, float]) -> str:
    valeurs = [0.0] * DIMENSION
    for indice, valeur in composantes:
        valeurs[indice] = valeur
    return "[" + ",".join(repr(v) for v in valeurs) + "]"


def e(indice: int) -> list[float]:
    valeurs = [0.0] * DIMENSION
    valeurs[indice] = 1.0
    return valeurs


class Corpus:
    """Construit un corpus par la connexion propriétaire (les écritures du rôle applicatif sont hors sujet ici)."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self.n = 0
        with psycopg.connect(dsn, autocommit=True) as c:
            self.matiere = c.execute("INSERT INTO matieres (nom) VALUES ('Réseaux') RETURNING id").fetchone()[0]

    def document(self, nom: str, *, etat="actif", statut="termine", tentative=1) -> uuid.UUID:
        self.n += 1
        with psycopg.connect(self.dsn, autocommit=True) as c:
            doc = c.execute(
                "INSERT INTO documents (nom, nom_fichier_origine, hash_sha256, matiere_id, categorie, etat) "
                "VALUES (%s, %s, %s, %s, 'cours', %s) RETURNING id",
                (nom, f"{nom}.pdf", f"hash-{self.n}", self.matiere, etat),
            ).fetchone()[0]
            c.execute(
                "INSERT INTO indexation (document_id, statut, tentative) VALUES (%s, %s, %s)", (doc, statut, tentative)
            )
        return doc

    def passage(
        self, doc, texte, embedding, *, page=1, tentative=1, quarantaine=False, modele=MODELE, section=None,
        modalite="texte",
    ) -> uuid.UUID:  # fmt: skip
        with psycopg.connect(self.dsn, autocommit=True) as c:
            return c.execute(
                "INSERT INTO passages (document_id, modalite, page, section, texte, embedding, modele_embedding, "
                "dimension, tentative, quarantaine) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
                (doc, modalite, page, section, texte, embedding, modele, DIMENSION, tentative, quarantaine),
            ).fetchone()[0]


def avec_retriever(base, action, **options):
    """Exécute `action(retriever)` avec un pool du rôle applicatif ouvert pour la durée de l'appel."""

    async def _executer():
        pool = creer_pool(base[1])
        await pool.open(wait=True)
        try:
            return await action(PgvectorRetriever(pool, MODELE, **options))
        finally:
            await pool.close()

    return asyncio.run(_executer())


def rechercher(base, texte, embedding, limite=20, **options):
    return avec_retriever(base, lambda r: r.rechercher(texte, embedding, limite), **options)


# --------------------------------------------------------------------------- filtre de contrat

MOT = "routage"  # présent dans le texte de tous les passages : le plein texte les trouverait tous sans filtre


def corpus_de_contrat(dsn):
    corpus = Corpus(dsn)
    proche = vec((0, 1.0))
    valides = {}
    valides["actif"] = corpus.passage(corpus.document("Document valide"), f"{MOT} valide", proche, page=2, section="IP")
    exclus = {
        "suppression_en_cours": corpus.passage(
            corpus.document("En suppression", etat="suppression_en_cours"), f"{MOT} suppression", proche
        ),
        "en_attente": corpus.passage(corpus.document("En attente", statut="en_attente"), f"{MOT} attente", proche),
        "en_cours": corpus.passage(corpus.document("En cours", statut="en_cours"), f"{MOT} encours", proche),
        "echec": corpus.passage(corpus.document("En échec", statut="echec"), f"{MOT} echec", proche),
    }
    doc_t2 = corpus.document("Réindexé", tentative=2)
    exclus["ancienne_tentative"] = corpus.passage(doc_t2, f"{MOT} ancienne", proche, tentative=1)
    valides["tentative_courante"] = corpus.passage(doc_t2, f"{MOT} courante", proche, tentative=2, page=7)
    doc_mixte = corpus.document("Avec quarantaine")
    exclus["quarantaine"] = corpus.passage(doc_mixte, f"{MOT} quarantaine", proche, quarantaine=True)
    exclus["autre_modele"] = corpus.passage(doc_mixte, f"{MOT} autre", proche, modele="autre-modele")
    valides["document_mixte"] = corpus.passage(doc_mixte, f"{MOT} normal", proche, page=4)
    return valides, exclus


def test_filtre_de_contrat_aucun_cas_exclu_n_est_renvoye(base_migree):
    valides, exclus = corpus_de_contrat(base_migree[0])
    trouves = rechercher(base_migree, MOT, e(0))
    ids = {p.passage_id for p in trouves}
    assert ids == set(valides.values())
    for cas, passage_id in exclus.items():
        assert passage_id not in ids, cas


@pytest.mark.parametrize("requete, nom", [(_VECTORIELLE, "vectorielle"), (_PLEIN_TEXTE, "plein texte")])
def test_filtre_de_contrat_dans_chaque_requete(base_migree, requete, nom):
    valides, exclus = corpus_de_contrat(base_migree[0])
    parametres = {"modele": MODELE, "vecteur": vec((0, 1.0)), "texte": MOT, "candidats": 50}
    with psycopg.connect(base_migree[1], row_factory=dict_row) as c:
        ids = {ligne["passage_id"] for ligne in c.execute(requete, parametres).fetchall()}
    assert ids == set(valides.values()), nom
    assert not ids & set(exclus.values()), nom


def test_comptage_des_documents_interrogeables(base_migree):
    corpus_de_contrat(base_migree[0])
    # Valide, réindexé (tentative courante) et avec quarantaine (un passage normal) : trois Documents.
    assert avec_retriever(base_migree, lambda r: r.compter_documents()) == 3


def test_document_dont_tous_les_passages_sont_exclus_n_est_pas_compte(base_migree):
    corpus = Corpus(base_migree[0])
    doc = corpus.document("Tout en quarantaine")
    corpus.passage(doc, MOT, vec((0, 1.0)), quarantaine=True)
    assert avec_retriever(base_migree, lambda r: r.compter_documents()) == 0
    assert rechercher(base_migree, MOT, e(0)) == []


def test_champs_du_passage_renvoye(base_migree):
    corpus = Corpus(base_migree[0])
    doc = corpus.document("Cours IP")
    pid = corpus.passage(doc, f"{MOT} des paquets", vec((0, 1.0)), page=5, section="Chapitre 2", modalite="visuel")
    (p,) = rechercher(base_migree, MOT, e(0))
    assert (p.passage_id, p.document_id, p.nom_document, p.matiere, p.matiere_id) == (
        pid, doc, "Cours IP", "Réseaux", corpus.matiere
    )  # fmt: skip
    assert (p.page, p.section, p.modalite, p.texte, p.rang) == (5, "Chapitre 2", "visuel", f"{MOT} des paquets", 1)


# --------------------------------------------------------------------------- fusion RRF


def test_fusion_rrf_ordre_et_dedoublonnage():
    # `a` est dans les deux listes : une seule fois, et en tête malgré un rang égal à `b` ou `c` dans une liste.
    assert fusionner_rrf([["a", "b", "c"], ["a", "c"]], 60, 20) == ["a", "c", "b"]
    assert fusionner_rrf([["x"], ["y"]], 60, 20) == ["x", "y"]  # égalité : ordre d'apparition
    assert fusionner_rrf([["a", "b", "c", "d"]], 60, 2) == ["a", "b"]  # limite
    assert fusionner_rrf([], 60, 20) == []
    assert fusionner_rrf([["a", "a", "b"]], 60, 20) == ["a", "b"]


def test_fusion_rrf_depart_a_score_egal():
    # Constante 0 : x (rang 1), y (rang 1) et b (rangs 2 et 2) ont tous le score 1. Départage : meilleur rang puis
    # ordre d'apparition (x avant y), jamais l'ordre de hachage.
    assert fusionner_rrf([["x", "b"], ["y", "b"]], 0, 20) == ["x", "y", "b"]
    assert fusionner_rrf([["b", "x"], ["y", "b"]], 0, 20)[0] == "b"  # score 1 + 1/2, plus fort
    # Même score, rangs différents : le meilleur rang gagne même s'il apparaît plus tard.
    assert fusionner_rrf([["m", "n"], ["o", "p", "n"]], 0, 1) == ["m"]
    assert fusionner_rrf([["z", "a", "q"], ["q", "z", "a"]], 60, 20)[:1] == ["z"]  # 1/61 + 1/62 > 1/63 + 1/61


def test_fusion_rrf_la_constante_change_les_ecarts():
    # `a` : rang 1 d'une seule liste ; `b` : rang 4 des deux listes. a > b seulement si constante < 2.
    listes = [["a", "x", "y", "b"], ["p", "q", "r", "b"]]
    ordre_60 = fusionner_rrf(listes, 60, 20)
    ordre_1 = fusionner_rrf(listes, 1, 20)
    assert ordre_60.index("b") < ordre_60.index("a")  # 2/64 > 1/61
    assert ordre_1.index("a") < ordre_1.index("b")  # 1/2 > 2/5


def test_fusion_dans_la_base_passage_present_dans_les_deux_listes(base_migree):
    corpus = Corpus(base_migree[0])
    doc = corpus.document("Cours")
    a = corpus.passage(doc, f"{MOT} paquets", vec((0, 1.0)))  # plus proche ET plein texte
    b = corpus.passage(doc, "texte sans le mot cherché", vec((0, 1.0), (1, 0.3)))  # vectoriel seulement
    c = corpus.passage(doc, f"{MOT} lointain", vec((2, 1.0)))  # plein texte, très loin en vectoriel
    trouves = rechercher(base_migree, MOT, e(0))
    # RRF : a = 1/61 + 1/61 ; c = 1/63 + 1/62 ; b = 1/62 ; chaque passage une seule fois.
    assert [p.passage_id for p in trouves] == [a, c, b]
    assert [p.rang for p in trouves] == [1, 2, 3]


def test_limite_de_vingt_passages_et_rang(base_migree):
    corpus = Corpus(base_migree[0])
    doc = corpus.document("Cours")
    for i in range(25):
        corpus.passage(doc, f"{MOT} numéro {i}", vec((0, 1.0), (1, 0.01 * (i + 1))), page=i + 1)
    trouves = rechercher(base_migree, MOT, e(0))
    assert len(trouves) == 20 and [p.rang for p in trouves] == list(range(1, 21))
    assert len({p.passage_id for p in trouves}) == 20
    assert len(rechercher(base_migree, MOT, e(0), limite=3)) == 3


def test_candidats_en_configuration(base_migree):
    corpus = Corpus(base_migree[0])
    doc = corpus.document("Cours")
    for i in range(6):
        corpus.passage(doc, f"sans correspondance {i}", vec((0, 1.0), (1, 0.01 * (i + 1))))
    assert len(rechercher(base_migree, "inconnu", e(0), candidats=4)) == 4  # vectoriel limité à 4 candidats


def test_plein_texte_francais_et_requete_libre(base_migree):
    corpus = Corpus(base_migree[0])
    doc = corpus.document("Cours")
    visee = corpus.passage(doc, "Les routeurs transmettent les paquets réseau.", vec((5, 1.0)))
    corpus.passage(doc, "Autre sujet : la cuisine.", vec((6, 1.0)))
    # Pluriel et accents (configuration `french`) ; syntaxe de recherche web inoffensive.
    premier = rechercher(base_migree, 'routeur "paquets" -cuisine OR; DROP TABLE x', e(9))[0]
    assert premier.passage_id == visee
    assert rechercher(base_migree, "", e(9)) != []  # requête vide : le vectoriel répond seul, sans erreur


# --------------------------------------------------------------------------- scans itératifs HNSW


def test_lecture_de_la_version_de_l_extension():
    assert lire_version("0.8.1") == (0, 8, 1) and lire_version("0.7.4") == (0, 7, 4)
    assert lire_version("0.8.0-rc1") == (0, 8, 0) and lire_version(None) is None and lire_version("x") is None
    assert prend_en_charge_scans_iteratifs((0, 8, 0)) and prend_en_charge_scans_iteratifs((1, 0, 0))
    assert not prend_en_charge_scans_iteratifs((0, 7, 4)) and not prend_en_charge_scans_iteratifs(None)


class FausseConnexion:
    def __init__(self, version: str | None, schema: str = "public") -> None:
        self.version, self.schema, self.requetes = version, schema, []

    async def execute(self, requete, *_):
        self.requetes.append(requete)
        version, schema = self.version, self.schema

        class _Curseur:
            async def fetchone(_):  # noqa: N805
                return {"extversion": version, "schema_vector": schema} if version else None

        return _Curseur()


def test_scans_iteratifs_actives_sur_une_version_recente(caplog):
    retriever = PgvectorRetriever(None, MODELE)
    connexion = FausseConnexion("0.8.0")
    with caplog.at_level(logging.INFO, logger="app.retriever"):
        asyncio.run(retriever._regler_hnsw(connexion))  # noqa: SLF001
    assert "SET LOCAL hnsw.iterative_scan = relaxed_order" in connexion.requetes
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def _texte(requete) -> str:
    return requete if isinstance(requete, str) else requete.as_string()


def test_schema_de_l_extension_ajoute_au_search_path_de_la_recherche():
    """Supabase installe `vector` dans `extensions`, hors du `search_path` du rôle applicatif : sans cet ajout, `<=>` est introuvable."""
    retriever = PgvectorRetriever(None, MODELE)
    connexion = FausseConnexion("0.8.0", schema="extensions")
    asyncio.run(retriever._regler_hnsw(connexion))  # noqa: SLF001
    asyncio.run(retriever._regler_hnsw(connexion))  # noqa: SLF001  (à chaque transaction, pas seulement à la première lecture)
    assert [_texte(r) for r in connexion.requetes].count('SET LOCAL search_path = public, "extensions"') == 2


def test_aucun_search_path_si_l_extension_est_dans_public():
    retriever = PgvectorRetriever(None, MODELE)
    connexion = FausseConnexion("0.8.0", schema="public")
    asyncio.run(retriever._regler_hnsw(connexion))  # noqa: SLF001
    assert not any("search_path" in _texte(r) for r in connexion.requetes)


@pytest.mark.parametrize("version", ["0.7.4", None])
def test_repli_ef_search_releve_et_avertissement(caplog, version):
    retriever = PgvectorRetriever(None, MODELE, ef_search_repli=321)
    connexion = FausseConnexion(version)
    with caplog.at_level(logging.INFO, logger="app.retriever"):
        asyncio.run(retriever._regler_hnsw(connexion))  # noqa: SLF001
        asyncio.run(retriever._regler_hnsw(connexion))  # noqa: SLF001
    assert "SET LOCAL hnsw.ef_search = 321" in connexion.requetes
    assert not any("iterative_scan" in r for r in connexion.requetes)
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1  # une seule fois


def test_recherche_correcte_avec_repli(base_migree, caplog):
    """La recherche reste correcte sans scans itératifs : ef_search relevé, avertissement, mêmes résultats."""
    valides, exclus = corpus_de_contrat(base_migree[0])

    async def action(retriever):
        retriever._poser_version((0, 7, 4))  # noqa: SLF001
        return await retriever.rechercher(MOT, e(0), 20)

    with caplog.at_level(logging.WARNING, logger="app.retriever"):
        trouves = avec_retriever(base_migree, action)
    assert {p.passage_id for p in trouves} == set(valides.values())
    assert any("sans scans itératifs" in r.getMessage() for r in caplog.records)


def test_version_reelle_detectee_et_scans_iteratifs_utilises(base_migree, caplog):
    async def action(retriever):
        version = await retriever.detecter_version()
        return version, await retriever.rechercher(MOT, e(0), 20)

    corpus = Corpus(base_migree[0])
    corpus.passage(corpus.document("Cours"), MOT, vec((0, 1.0)))
    with caplog.at_level(logging.INFO, logger="app.retriever"):
        version, trouves = avec_retriever(base_migree, action)
    assert version is not None and len(trouves) == 1
    if prend_en_charge_scans_iteratifs(version):  # image pgvector 0.8+ : `SET LOCAL` réussi sur la vraie base
        assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


class ConnexionEspion:
    """Enveloppe d'une vraie connexion : note le SQL émis et lit les réglages DANS la transaction de recherche,
    juste avant chaque requête de candidats."""

    def __init__(self, vraie, journal) -> None:
        self._vraie, self.journal = vraie, journal

    def transaction(self):
        return self._vraie.transaction()

    async def execute(self, requete, *args):
        self.journal.append(("sql", requete))
        if requete in (_VECTORIELLE, _PLEIN_TEXTE):
            for reglage in ("hnsw.iterative_scan", "statement_timeout"):
                curseur = await self._vraie.execute(f"SELECT current_setting('{reglage}') AS v")
                self.journal.append((reglage, (await curseur.fetchone())["v"]))
        return await self._vraie.execute(requete, *args)


class ContexteEspion:
    def __init__(self, contexte, journal) -> None:
        self._contexte, self._journal = contexte, journal

    async def __aenter__(self):
        return ConnexionEspion(await self._contexte.__aenter__(), self._journal)

    async def __aexit__(self, *erreur):
        return await self._contexte.__aexit__(*erreur)


class PoolEspion:
    def __init__(self, pool, journal) -> None:
        self._pool, self._journal = pool, journal

    def connection(self):
        return ContexteEspion(self._pool.connection(), self._journal)


def test_scans_iteratifs_et_delai_actifs_pendant_la_requete_sur_un_corpus_selectif(base_migree):
    """Corpus de plus de 50 passages exclus, très proches de la question, et 3 valides plus lointains : le filtre est
    sélectif. Les réglages sont lus DANS la transaction, juste avant chaque requête de candidats (même connexion)."""
    corpus = Corpus(base_migree[0])
    exclu = corpus.document("Quarantaine")
    for i in range(60):  # plus que les 50 candidats : sans scan itératif, le filtre viderait la liste
        corpus.passage(exclu, f"{MOT} exclu {i}", vec((0, 1.0), (1, 0.001 * (i + 1))), quarantaine=True)
    valide = corpus.document("Valide")
    attendus = {corpus.passage(valide, f"{MOT} valide {i}", vec((2 + i, 1.0), (0, 0.2))) for i in range(3)}
    journal: list = []

    async def action(retriever):
        retriever._pool = PoolEspion(retriever._pool, journal)  # noqa: SLF001
        await retriever.detecter_version()  # lue avant l'espion : le journal ne contient que la recherche
        journal.clear()
        return await retriever.rechercher("zzzinconnu", e(0), 20), journal  # vectoriel seul (aucune correspondance texte)

    trouves, journal = avec_retriever(base_migree, action, statement_timeout_ms=7000)
    assert {p.passage_id for p in trouves} == attendus  # le filtre sélectif ne réduit pas le rappel
    reglages = [(nom, valeur) for nom, valeur in journal if nom != "sql"]
    assert reglages == [
        ("hnsw.iterative_scan", "relaxed_order"), ("statement_timeout", "7s"),
        ("hnsw.iterative_scan", "relaxed_order"), ("statement_timeout", "7s"),
    ]  # fmt: skip  (vectorielle puis plein texte, dans la même transaction)
    sql = [valeur for nom, valeur in journal if nom == "sql"]
    assert sql[0] == "SET LOCAL statement_timeout = 7000" and "SET LOCAL hnsw.iterative_scan = relaxed_order" in sql


def test_statement_timeout_aussi_pour_le_comptage(base_migree):
    journal: list = []

    async def action(retriever):
        retriever._pool = PoolEspion(retriever._pool, journal)  # noqa: SLF001
        return await retriever.compter_documents()

    assert avec_retriever(base_migree, action, statement_timeout_ms=4000) == 0
    assert ("sql", "SET LOCAL statement_timeout = 4000") in journal


def test_comptage_par_exists_sans_jointure_complete():
    requete = module_retriever._COMPTE_DOCUMENTS  # noqa: SLF001
    assert "EXISTS" in requete and "LIMIT 1" in requete and "count(DISTINCT" not in requete
    assert "JOIN passages" not in requete


def test_les_reglages_ne_fuient_pas_hors_de_la_transaction(base_migree):
    async def action(retriever):
        await retriever.rechercher(MOT, e(0), 20)
        async with retriever._pool.connection() as connexion:  # noqa: SLF001
            curseur = await connexion.execute("SELECT current_setting('statement_timeout') AS v")
            return (await curseur.fetchone())["v"]

    assert avec_retriever(base_migree, action, statement_timeout_ms=7000) != "7s"  # `SET LOCAL` seulement


# --------------------------------------------------------------------------- similarités par paires (sélection MMR)


def test_similarites_cosinus_attachees_pour_les_seuls_passages_renvoyes(base_migree):
    corpus = Corpus(base_migree[0])
    doc = corpus.document("Cours")
    a = corpus.passage(doc, f"{MOT} a", vec((0, 1.0)), page=1)
    b = corpus.passage(doc, f"{MOT} b", vec((0, 1.0), (1, 1.0)), page=2)  # cosinus avec a : 1/sqrt(2)
    c = corpus.passage(doc, f"{MOT} c", vec((1, 1.0)), page=3)  # orthogonal à a : 0
    corpus.passage(doc, "sans le mot", vec((2, 1.0)), page=4)  # vectoriel seulement : hors des 3 renvoyés
    trouves = rechercher(base_migree, MOT, e(0), limite=3)
    par_id = {p.passage_id: p for p in trouves}
    assert set(par_id) == {a, b, c}
    for p in trouves:
        assert set(p.similarites) == set(par_id) - {p.passage_id}  # les autres passages renvoyés, jamais lui-même ni d
    assert par_id[a].similarites[b] == pytest.approx(2**-0.5, abs=1e-6) == par_id[b].similarites[a]
    assert par_id[a].similarites[c] == pytest.approx(0.0, abs=1e-6)
    assert par_id[b].similarites[c] == pytest.approx(2**-0.5, abs=1e-6)
    assert par_id[a] == dataclasses.replace(par_id[a], similarites={})  # hors comparaison


def test_un_seul_passage_aucune_requete_de_similarite(base_migree):
    corpus = Corpus(base_migree[0])
    corpus.passage(corpus.document("Cours"), MOT, vec((0, 1.0)))
    (p,) = rechercher(base_migree, MOT, e(0))
    assert p.similarites == {}


def test_echec_du_calcul_des_similarites_n_est_pas_une_panne(base_migree, caplog, monkeypatch):
    corpus = Corpus(base_migree[0])
    doc = corpus.document("Cours")
    ids = {corpus.passage(doc, f"{MOT} {i}", vec((0, 1.0), (1, 0.1 * i)), page=i) for i in range(1, 4)}
    monkeypatch.setattr(module_retriever, "_SIMILARITES", "SELECT colonne_inexistante FROM passages WHERE id = ANY(%(ids)s)")
    with caplog.at_level(logging.DEBUG):
        trouves = rechercher(base_migree, "QUESTION-SECRETE-XYZ " + MOT, e(0))
    assert {p.passage_id for p in trouves} == ids and [p.rang for p in trouves] == [1, 2, 3]
    assert all(p.similarites == {} for p in trouves)
    avertissements = [r for r in caplog.records if r.name == "app.retriever" and r.levelno == logging.WARNING]
    assert [r.getMessage() for r in avertissements] == ["Similarités des passages indisponibles : UndefinedColumn"]
    journal = "".join(r.getMessage() + str(vars(r)) for r in caplog.records)
    assert "QUESTION-SECRETE" not in journal and "colonne_inexistante" not in journal and base_migree[1] not in journal
    assert not [r for r in caplog.records if r.name == "app.retriever" and r.levelno >= logging.ERROR]


def test_requete_de_similarite_bornee_aux_ids_renvoyes_sans_transfert_de_vecteur():
    requete = module_retriever._SIMILARITES  # noqa: SLF001
    assert "a.id = ANY(%(ids)s)" in requete and "b.id = ANY(%(ids)s)" in requete and "a.id < b.id" in requete
    assert "<=>" in requete and "SELECT a.id AS a, b.id AS b, (1 - (a.embedding <=> b.embedding))" in requete


# --------------------------------------------------------------------------- pannes


def test_panne_de_la_base_devient_recherche_indisponible_sans_detail(base_migree, caplog):
    async def action(retriever):
        await retriever._pool.close()  # noqa: SLF001
        with pytest.raises(RechercheIndisponible) as exc:
            await retriever.rechercher("QUESTION-SECRETE-XYZ", e(0), 20)
        with pytest.raises(RechercheIndisponible):
            await retriever.compter_documents()
        return str(exc.value)

    async def _executer():
        pool = creer_pool(base_migree[1])
        await pool.open(wait=True)
        return await action(PgvectorRetriever(pool, MODELE))

    with caplog.at_level(logging.DEBUG):
        message = asyncio.run(_executer())
    assert "QUESTION-SECRETE" not in message
    assert "QUESTION-SECRETE" not in "".join(r.getMessage() + str(vars(r)) for r in caplog.records)


def test_module_expose_les_requetes_du_contrat():
    for requete in (module_retriever._VECTORIELLE, module_retriever._PLEIN_TEXTE, module_retriever._COMPTE_DOCUMENTS):  # noqa: SLF001
        assert "d.etat = 'actif'" in requete and "i.statut = 'termine'" in requete
        assert "p.tentative = i.tentative" in requete and "p.quarantaine = false" in requete
        assert "p.modele_embedding = %(modele)s" in requete
    assert "websearch_to_tsquery('french'" in module_retriever._PLEIN_TEXTE  # noqa: SLF001
    assert "<=>" in module_retriever._VECTORIELLE  # noqa: SLF001
