"""Adaptateur pgvector du port `Retriever` (AD-31) : recherche hybride vectorielle et plein texte, fusion RRF.

Une seule transaction en lecture par recherche : `SET LOCAL hnsw.iterative_scan` (scans itératifs, pgvector 0.8+)
pour que le filtre ne réduise pas le rappel ; sur une version plus ancienne, `SET LOCAL hnsw.ef_search` relevé et
un avertissement (une seule fois). Puis deux requêtes de 50 candidats (distance cosinus ; `websearch_to_tsquery`
française sur `passages.recherche`), fusionnées par RRF en Python. Enfin, dans la même transaction et pour les seuls
passages finalement renvoyés, les similarités cosinus par paires (`_SIMILARITES`, calculées en base : aucun vecteur
n'est transféré), attachées à chaque `PassageTrouve` pour la sélection MMR du pipeline ; un échec de ce calcul (point de
sauvegarde annulé) laisse les similarités vides et n'est jamais une panne de recherche.

FILTRE DE CONTRAT, identique dans toutes les requêtes (`_FILTRE`, repris tel quel par le comptage) : `documents.etat = 'actif'`,
`indexation.statut = 'termine'`, `passages.tentative = indexation.tentative`, `passages.quarantaine = false`,
`passages.modele_embedding` = modèle courant de la configuration.

L'adaptateur lit les tables du module `documents` par du SQL en lecture seule : c'est le rôle du port (AD-31) et
il ne passe ni par un repository ni par un service d'un autre module (AR-3). Ni le texte de la question ni celui
des passages ne sont journalisés ; une panne devient `RechercheIndisponible` sans détail.
"""

import logging
import re
import uuid

from psycopg import AsyncConnection, sql
from psycopg_pool import AsyncConnectionPool

from app.adapters.pgvector.fusion import fusionner_rrf
from app.ports.retriever import PassageTrouve, RechercheIndisponible

journal = logging.getLogger("app.retriever")
# Version de `vector` : journalisée au démarrage avec celle de l'indexation (même journal, hors requête).
journal_version = logging.getLogger("app.indexation")

VERSION_SCANS_ITERATIFS = (0, 8, 0)

_FILTRE = """
    d.etat = 'actif'
    AND i.statut = 'termine'
    AND p.tentative = i.tentative
    AND p.quarantaine = false
    AND p.modele_embedding = %(modele)s
"""

_JOINTURES = """
    FROM passages p
    JOIN documents d ON d.id = p.document_id
    JOIN indexation i ON i.document_id = d.id
"""

_CHAMPS = (
    "p.id AS passage_id, p.document_id, d.nom AS nom_document, d.matiere_id, m.nom AS matiere, "
    "p.page, p.section, p.modalite, p.texte"
)

# `similarite_question` : similarité cosinus question / passage (1 - distance), tracée par le pipeline (couverture par le cours).
_VECTORIELLE = f"""
    SELECT {_CHAMPS}, (1 - (p.embedding <=> %(vecteur)s))::float8 AS similarite_question
    {_JOINTURES}
    JOIN matieres m ON m.id = d.matiere_id
    WHERE {_FILTRE}
    ORDER BY p.embedding <=> %(vecteur)s, p.id
    LIMIT %(candidats)s
"""

_PLEIN_TEXTE = f"""
    SELECT {_CHAMPS}
    {_JOINTURES}
    JOIN matieres m ON m.id = d.matiere_id,
         websearch_to_tsquery('french', %(texte)s) AS requete
    WHERE {_FILTRE} AND p.recherche @@ requete
    ORDER BY ts_rank_cd(p.recherche, requete) DESC, p.id
    LIMIT %(candidats)s
"""

# Similarités cosinus par paires des passages renvoyés (n·(n−1)/2 paires, n <= `RECHERCHE_PASSAGES_MAX`) : la distance est calculée en
# base, seuls trois scalaires par paire remontent. `search_path` de la transaction : celui de la recherche (opérateur `<=>`).
_SIMILARITES = """
    SELECT a.id AS a, b.id AS b, (1 - (a.embedding <=> b.embedding))::float8 AS similarite
    FROM passages a
    JOIN passages b ON a.id < b.id
    WHERE a.id = ANY(%(ids)s) AND b.id = ANY(%(ids)s)
"""

# Documents interrogeables : actifs, indexation terminée, ET au moins un passage éligible (EXISTS ... LIMIT 1 :
# aucune jointure complète sur les passages). Même filtre de contrat que les recherches.
_COMPTE_DOCUMENTS = """
    SELECT count(*) AS nombre
    FROM documents d
    JOIN indexation i ON i.document_id = d.id
    WHERE d.etat = 'actif'
      AND i.statut = 'termine'
      AND EXISTS (
          SELECT 1 FROM passages p
          WHERE p.document_id = d.id
            AND p.tentative = i.tentative
            AND p.quarantaine = false
            AND p.modele_embedding = %(modele)s
          LIMIT 1
      )
"""

# Version ET schéma de `vector` : sur Supabase l'extension vit dans `extensions`, hors du `search_path` du rôle applicatif (`"$user", public`),
# où l'opérateur `<=>` est alors introuvable (`UndefinedFunction`). Le schéma est ajouté au `search_path` de la transaction de recherche.
_VERSION = (
    "SELECT e.extversion, n.nspname AS schema_vector FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace "
    "WHERE e.extname = 'vector'"
)


def lire_version(brut: str | None) -> tuple[int, ...] | None:
    """`0.8.1` -> (0, 8, 1) ; `None` si la version est absente ou illisible."""
    if not brut:
        return None
    morceaux = re.findall(r"\d+", brut)[:3]
    return tuple(int(m) for m in morceaux) if morceaux else None


def prend_en_charge_scans_iteratifs(version: tuple[int, ...] | None) -> bool:
    return version is not None and version >= VERSION_SCANS_ITERATIFS


def _format_vecteur(vecteur: list[float]) -> str:
    return "[" + ",".join(repr(float(x)) for x in vecteur) + "]"


class PgvectorRetriever:
    def __init__(
        self,
        pool: AsyncConnectionPool,
        modele_embedding: str,
        candidats: int = 50,
        rrf_constante: int = 60,
        ef_search_repli: int = 200,
        statement_timeout_ms: int = 9000,
        similarites_timeout_ms: int = 1500,
    ) -> None:
        self._pool = pool
        self._modele = modele_embedding
        self._candidats = candidats
        self._rrf = rrf_constante
        self._ef_search = ef_search_repli
        self._timeout_ms = int(statement_timeout_ms)
        # Budget propre du calcul des similarités (dernière requête de la transaction) : jamais au-delà du délai de la recherche.
        self._timeout_similarites_ms = min(int(similarites_timeout_ms), self._timeout_ms)
        self._version: tuple[int, ...] | None = None
        self._version_lue = False
        self._schema_vector: str | None = None

    # ------------------------------------------------------------------ version de `vector`

    async def detecter_version(self) -> tuple[int, ...] | None:
        """Lit (une fois) la version de l'extension `vector`, la journalise et signale l'absence de scans
        itératifs. Appelée à la première recherche (la version est déjà journalisée au démarrage par l'indexation :
        aucune requête supplémentaire au démarrage) ; un échec de lecture n'est jamais bloquant."""
        if self._version_lue:
            return self._version
        try:
            async with self._pool.connection() as connexion:
                curseur = await connexion.execute(_VERSION)
                ligne = await curseur.fetchone()
        except Exception as exc:
            journal_version.warning("Version de l'extension vector illisible : %s", type(exc).__name__)
            return None
        self._schema_vector = ligne["schema_vector"] if ligne else None
        self._poser_version(lire_version(ligne["extversion"] if ligne else None))
        return self._version

    def _poser_version(self, version: tuple[int, ...] | None) -> None:
        self._version = version
        self._version_lue = True
        texte = ".".join(str(n) for n in version) if version else "inconnue"
        if prend_en_charge_scans_iteratifs(version):
            journal_version.info("Recherche : scans itératifs HNSW activés", extra={"version_vector": texte})
        else:
            journal_version.warning(
                "Extension vector %s sans scans itératifs HNSW (0.8.0 requise) : ef_search relevé à %d",
                texte,
                self._ef_search,
            )

    async def _borner_requete(self, connexion: AsyncConnection) -> None:
        """`SET LOCAL statement_timeout` : une requête lente est annulée côté base (un peu avant le délai de 10 s)."""
        await connexion.execute(f"SET LOCAL statement_timeout = {self._timeout_ms}")  # entier : pas d'injection

    async def _regler_hnsw(self, connexion: AsyncConnection) -> None:
        if not self._version_lue:
            curseur = await connexion.execute(_VERSION)
            ligne = await curseur.fetchone()
            self._schema_vector = ligne["schema_vector"] if ligne else None
            self._poser_version(lire_version(ligne["extversion"] if ligne else None))
        if self._schema_vector and self._schema_vector != "public":
            await connexion.execute(sql.SQL("SET LOCAL search_path = public, {}").format(sql.Identifier(self._schema_vector)))
        if prend_en_charge_scans_iteratifs(self._version):
            await connexion.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
        else:
            await connexion.execute(f"SET LOCAL hnsw.ef_search = {int(self._ef_search)}")  # entier : pas d'injection

    # ------------------------------------------------------------------ port

    async def rechercher(self, texte: str, embedding: list[float], limite: int = 20) -> list[PassageTrouve]:
        parametres = {
            "modele": self._modele,
            "vecteur": _format_vecteur(embedding),
            "texte": texte,
            "candidats": self._candidats,
        }
        try:
            async with self._pool.connection() as connexion:
                async with connexion.transaction():
                    await self._borner_requete(connexion)
                    await self._regler_hnsw(connexion)
                    vectorielle = await (await connexion.execute(_VECTORIELLE, parametres)).fetchall()
                    plein_texte = await (await connexion.execute(_PLEIN_TEXTE, parametres)).fetchall()
                    ordre = self._ordre(vectorielle, plein_texte, limite)
                    similarites = await self._similarites(connexion, ordre)
        except Exception as exc:  # panne ou délai : aucun détail (ni texte, ni DSN) dans le journal
            journal.error("Recherche de passages en échec : %s", type(exc).__name__)
            raise RechercheIndisponible("Recherche indisponible") from None
        return self._fusionner(vectorielle, plein_texte, limite, similarites)

    def _ordre(self, vectorielle: list[dict], plein_texte: list[dict], limite: int) -> list[uuid.UUID]:
        return fusionner_rrf(
            [[x["passage_id"] for x in vectorielle], [x["passage_id"] for x in plein_texte]], self._rrf, limite
        )

    async def _similarites(
        self, connexion: AsyncConnection, ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, dict[uuid.UUID, float]]:
        """Similarités cosinus par paires des passages `ids`, dans la transaction de recherche, sous un point de
        sauvegarde et sous son propre `statement_timeout` court (il ne peut pas pousser la recherche au-delà de son délai) :
        un échec (erreur SQL, délai) l'annule seul et donne des similarités vides, sans détail au journal."""
        similarites: dict[uuid.UUID, dict[uuid.UUID, float]] = {pid: {} for pid in ids}
        if len(ids) < 2:
            return similarites
        try:
            async with connexion.transaction():  # point de sauvegarde
                # entier : pas d'injection ; annulé avec le point de sauvegarde en cas d'échec, dernière requête sinon
                await connexion.execute(f"SET LOCAL statement_timeout = {self._timeout_similarites_ms}")
                lignes = await (await connexion.execute(_SIMILARITES, {"ids": list(ids)})).fetchall()
        except Exception as exc:
            journal.warning("Similarités des passages indisponibles : %s", type(exc).__name__)
            return {pid: {} for pid in ids}
        for ligne in lignes:
            if ligne["similarite"] is None:  # vecteur absent : ressemblance inconnue (0 pour la sélection)
                continue
            valeur = float(ligne["similarite"])
            similarites[ligne["a"]][ligne["b"]] = valeur
            similarites[ligne["b"]][ligne["a"]] = valeur
        return similarites

    def _fusionner(
        self,
        vectorielle: list[dict],
        plein_texte: list[dict],
        limite: int,
        similarites: dict[uuid.UUID, dict[uuid.UUID, float]] | None = None,
    ) -> list[PassageTrouve]:
        lignes: dict[uuid.UUID, dict] = {}
        for ligne in (*vectorielle, *plein_texte):
            lignes.setdefault(ligne["passage_id"], ligne)
        # Similarité avec la question : seulement pour un passage trouvé par la recherche vectorielle (sinon `None`).
        proximites: dict[uuid.UUID, float] = {}
        for ligne in vectorielle:
            valeur = ligne.get("similarite_question")
            if valeur is not None:
                proximites[ligne["passage_id"]] = float(valeur)
        ordre = self._ordre(vectorielle, plein_texte, limite)
        similarites = similarites or {}
        return [
            PassageTrouve(
                passage_id=lignes[pid]["passage_id"],
                document_id=lignes[pid]["document_id"],
                nom_document=lignes[pid]["nom_document"],
                matiere_id=lignes[pid]["matiere_id"],
                matiere=lignes[pid]["matiere"],
                page=lignes[pid]["page"],
                section=lignes[pid]["section"],
                modalite=lignes[pid]["modalite"],
                texte=lignes[pid]["texte"],
                rang=rang,
                similarites=similarites.get(pid, {}),
                similarite_question=proximites.get(pid),
            )
            for rang, pid in enumerate(ordre, start=1)
        ]

    async def compter_documents(self) -> int:
        try:
            async with self._pool.connection() as connexion:
                async with connexion.transaction():
                    await self._borner_requete(connexion)
                    curseur = await connexion.execute(_COMPTE_DOCUMENTS, {"modele": self._modele})
                    ligne = await curseur.fetchone()
        except Exception as exc:
            journal.error("Comptage des documents en échec : %s", type(exc).__name__)
            raise RechercheIndisponible("Recherche indisponible") from None
        return int(ligne["nombre"])
