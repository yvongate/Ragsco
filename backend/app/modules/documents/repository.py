"""Accès SQL du module documents (seul écrivain de `matieres`, `documents` et `indexation`)."""

import uuid
from datetime import datetime

from psycopg import AsyncConnection
from psycopg.errors import UniqueViolation

from app.core.errors import ErreurApplicative

CONTRAINTE_HASH = "documents_hash_sha256_unique"
TENTATIVES_MATIERE = 3


class DoublonHash(Exception):
    """Un Document de même SHA-256 existe déjà (contrainte d'unicité, y compris envois simultanés)."""


async def id_par_hash(connexion: AsyncConnection, hash_sha256: str) -> uuid.UUID | None:
    curseur = await connexion.execute(
        "SELECT id FROM documents WHERE hash_sha256 = %s", (hash_sha256,)
    )
    ligne = await curseur.fetchone()
    return ligne["id"] if ligne else None


async def id_et_etat_par_hash(connexion: AsyncConnection, hash_sha256: str) -> tuple[uuid.UUID, str] | None:
    """(identifiant, état) du Document de ce hash ; `None` s'il n'y en a pas."""
    curseur = await connexion.execute(
        "SELECT id, etat FROM documents WHERE hash_sha256 = %s", (hash_sha256,)
    )
    ligne = await curseur.fetchone()
    return (ligne["id"], ligne["etat"]) if ligne else None


async def document_existe(connexion: AsyncConnection, document_id: uuid.UUID) -> bool:
    curseur = await connexion.execute("SELECT 1 FROM documents WHERE id = %s", (document_id,))
    return await curseur.fetchone() is not None


async def obtenir_ou_creer_matiere(connexion: AsyncConnection, nom: str) -> dict:
    """Matière de ce nom (casse et accents ignorés), créée au besoin de façon idempotente.

    `INSERT … ON CONFLICT DO NOTHING` puis lecture : sûr sous concurrence. Un insert concurrent non
    encore validé fait attendre le second jusqu'à sa validation, la lecture suivante voit alors la ligne.
    """
    # Un renommage concurrent peut retirer la clé entre l'INSERT ignoré et la lecture : on recommence (3 fois).
    for _ in range(TENTATIVES_MATIERE):
        await connexion.execute(
            "INSERT INTO matieres (nom) VALUES (%s) ON CONFLICT DO NOTHING", (nom,)
        )
        curseur = await connexion.execute(
            "SELECT id, nom FROM matieres WHERE matiere_cle(nom) = matiere_cle(%s)", (nom,)
        )
        ligne = await curseur.fetchone()
        if ligne is not None:
            return ligne
    raise ErreurApplicative("SERVICE_INDISPONIBLE", "Service indisponible.", 503, 1)


async def inserer_document(
    connexion: AsyncConnection,
    *,
    document_id: uuid.UUID,
    nom: str,
    nom_fichier_origine: str,
    taille_octets: int,
    hash_sha256: str,
    matiere_id: uuid.UUID,
    categorie: str,
    description: str | None,
) -> dict:
    """Insère le Document ; lève `DoublonHash` si le SHA-256 existe déjà."""
    try:
        curseur = await connexion.execute(
            "INSERT INTO documents (id, nom, nom_fichier_origine, format, taille_octets, hash_sha256, "
            "matiere_id, categorie, description) VALUES (%s, %s, %s, 'pdf', %s, %s, %s, %s, %s) "
            "RETURNING importe_le",
            (
                document_id,
                nom,
                nom_fichier_origine,
                taille_octets,
                hash_sha256,
                matiere_id,
                categorie,
                description,
            ),
        )
    except UniqueViolation as exc:
        if exc.diag.constraint_name == CONTRAINTE_HASH:
            raise DoublonHash from None
        raise
    return await curseur.fetchone()


async def creer_indexation(connexion: AsyncConnection, document_id: uuid.UUID) -> str:
    """Ligne d'indexation `en_attente` (valeur par défaut) ; renvoie le statut."""
    curseur = await connexion.execute(
        "INSERT INTO indexation (document_id) VALUES (%s) RETURNING statut", (document_id,)
    )
    return (await curseur.fetchone())["statut"]


# Table de correspondance fermée : seules ces expressions SQL entrent dans la requête de liste
# (jamais une valeur reçue). Clé de tri insensible à la casse et aux accents pour les noms.
CLES_TRI = {
    "nom": ("matiere_cle(d.nom)", "text"),
    "matiere": ("matiere_cle(m.nom)", "text"),
    "importe_le": ("d.importe_le", "timestamptz"),
    # Ordre du cycle de vie (et non alphabétique) : en_attente, en_cours, termine, echec.
    "statut": (
        "CASE i.statut WHEN 'en_attente' THEN 0 WHEN 'en_cours' THEN 1 "
        "WHEN 'termine' THEN 2 ELSE 3 END",
        "int",
    ),
}
SENS = {"asc": ("ASC", ">"), "desc": ("DESC", "<")}


# Suivi exposé par la liste : le code d'échec n'a de sens qu'en `echec` (jamais de message technique).
COLONNES_SUIVI = (
    "i.pages_total AS _pages_total, i.pages_traitees AS _pages_traitees, "
    "CASE WHEN i.statut = 'echec' THEN i.code_erreur END AS code_erreur"
)


def forme_suivi(ligne: dict) -> dict:
    """Remplace les colonnes brutes de progression par `progression` (`en_cours` seulement, sinon nul)."""
    ligne = dict(ligne)
    total, traitees = ligne.pop("_pages_total"), ligne.pop("_pages_traitees")
    ligne["progression"] = (
        {"pages_total": total, "pages_traitees": traitees} if ligne["statut"] == "en_cours" else None
    )
    return ligne


def echapper_like(texte: str) -> str:
    """Barre oblique inverse, `%` et `_` deviennent du texte littéral dans un LIKE (ESCAPE barre oblique)."""
    return texte.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def lister_documents(
    connexion: AsyncConnection,
    *,
    tri: str,
    sens: str,
    q: str,
    apres: tuple[str | datetime, uuid.UUID] | None,
    limite: int,
) -> list[dict]:
    """Documents (hors `suppression_en_cours`) triés par (clé, identifiant), après le curseur `apres`.

    Chaque ligne porte `cle` : valeur de tri brute, pour construire le curseur suivant.
    """
    expression, type_sql = CLES_TRI[tri]
    ordre, comparateur = SENS[sens]
    conditions = ["d.etat <> 'suppression_en_cours'"]
    params: list = []
    if q:
        conditions.append(
            "(matiere_cle(d.nom) LIKE '%%' || matiere_cle(%s) || '%%' ESCAPE '\\' "
            "OR matiere_cle(m.nom) LIKE '%%' || matiere_cle(%s) || '%%' ESCAPE '\\')"
        )
        motif = echapper_like(q)
        params += [motif, motif]
    if apres is not None:
        conditions.append(f"({expression}, d.id) {comparateur} (%s::{type_sql}, %s)")
        params += [apres[0], apres[1]]
    params.append(limite)
    requete = (
        f"SELECT d.id, d.nom, d.format, d.taille_octets, m.nom AS matiere, d.categorie, "
        f"d.description, d.importe_le, d.contenu_suspect, i.statut, {COLONNES_SUIVI}, {expression} AS cle "
        "FROM documents d JOIN matieres m ON m.id = d.matiere_id "
        "JOIN indexation i ON i.document_id = d.id "
        f"WHERE {' AND '.join(conditions)} "
        f"ORDER BY {expression} {ordre}, d.id {ordre} LIMIT %s"
    )
    curseur = await connexion.execute(requete, params)
    return [forme_suivi(ligne) for ligne in await curseur.fetchall()]


async def document_actif_par_id(connexion: AsyncConnection, document_id: uuid.UUID) -> dict | None:
    """Document `actif` (même forme qu'une ligne de liste, sans `cle`) ; `None` s'il n'existe pas."""
    curseur = await connexion.execute(
        "SELECT d.id, d.nom, d.format, d.taille_octets, m.nom AS matiere, d.categorie, "
        f"d.description, d.importe_le, d.contenu_suspect, i.statut, {COLONNES_SUIVI} "
        "FROM documents d JOIN matieres m ON m.id = d.matiere_id "
        "JOIN indexation i ON i.document_id = d.id "
        "WHERE d.id = %s AND d.etat = 'actif'",
        (document_id,),
    )
    ligne = await curseur.fetchone()
    return forme_suivi(ligne) if ligne else None


# Documents actifs seulement : même périmètre que la liste (`suppression_en_cours` exclus).
_NB_DOCUMENTS = (
    "(SELECT count(*) FROM documents d WHERE d.matiere_id = m.id AND d.etat = 'actif')::int AS nb_documents"
)


async def lister_matieres(connexion: AsyncConnection) -> list[dict]:
    curseur = await connexion.execute(
        f"SELECT m.id, m.nom, {_NB_DOCUMENTS} FROM matieres m ORDER BY matiere_cle(m.nom), m.id"
    )
    return await curseur.fetchall()


# --------------------------------------------------------------------------- métadonnées générées (couverture par le cours, 0027)

TITRES_DOCUMENTS_MAX = 60  # titres lus pour la classification des questions


async def lister_titres_documents(connexion: AsyncConnection, limite: int = TITRES_DOCUMENTS_MAX) -> list[dict]:
    """Titre généré et nom du fichier de chaque Document actif pour la classification des questions ; `limite` au plus,
    les plus récents d'abord (mêmes Documents que la liste : `suppression_en_cours` exclus)."""
    curseur = await connexion.execute(
        "SELECT d.titre_genere, d.nom FROM documents d WHERE d.etat = 'actif' "
        "ORDER BY d.importe_le DESC, d.id LIMIT %s",
        (limite,),
    )
    return await curseur.fetchall()


async def lister_mots_cles_documents(connexion: AsyncConnection) -> list[dict]:
    """Identifiant et mots-clés générés (`mots_cles`, ordre stocké) de chaque Document actif qui en porte, pour contextualiser la
    requête web (mêmes Documents que la liste : `suppression_en_cours` exclus)."""
    curseur = await connexion.execute(
        "SELECT d.id, d.mots_cles FROM documents d WHERE d.etat = 'actif' AND d.mots_cles IS NOT NULL"
    )
    return await curseur.fetchall()


async def lire_extrait_document(
    connexion: AsyncConnection, document_id: uuid.UUID, pages_max: int, caracteres_max: int
) -> tuple[str, int] | None:
    """Début d'un Document dont l'indexation est terminée et tentative de cette indexation : texte natif puis description de la
    vision de ses `pages_max` premières pages (tentative courante, hors quarantaine), plafonné à `caracteres_max` caractères (chaîne
    vide : aucun passage utilisable) ; `None` si le Document n'est pas actif ou pas indexé (`termine`)."""
    curseur = await connexion.execute(
        "SELECT i.tentative FROM documents d JOIN indexation i ON i.document_id = d.id "
        "WHERE d.id = %s AND d.etat = 'actif' AND i.statut = 'termine'",
        (document_id,),
    )
    indexe = await curseur.fetchone()
    if indexe is None:
        return None
    curseur = await connexion.execute(
        "SELECT p.texte FROM passages p WHERE p.document_id = %s AND p.tentative = %s AND p.quarantaine = false AND p.page <= %s "
        "ORDER BY p.page, CASE p.modalite WHEN 'texte' THEN 0 ELSE 1 END, p.cree_le, p.id",
        (document_id, indexe["tentative"], pages_max),
    )
    morceaux: list[str] = []
    total = 0
    for ligne in await curseur.fetchall():
        if total >= caracteres_max:
            break
        morceau = ligne["texte"][: caracteres_max - total]
        morceaux.append(morceau)
        total += len(morceau) + 2
    return "\n\n".join(morceaux)[:caracteres_max], indexe["tentative"]


async def ecrire_metadonnees(
    connexion: AsyncConnection,
    document_id: uuid.UUID,
    tentative: int,
    titre: str | None,
    resume: str | None,
    mots_cles: list[str] | None,
) -> bool:
    """Écrit (ou remet à nul) les métadonnées générées d'un Document actif, SEULEMENT si l'indexation `tentative` (celle dont
    l'extrait a été lu) est toujours la courante et terminée : une tentative dépassée (réindexation lancée entre-temps) ou la
    commande n'écrasent jamais les métadonnées d'une indexation plus récente. Faux si rien n'est écrit."""
    curseur = await connexion.execute(
        "UPDATE documents d SET titre_genere = %s, resume_genere = %s, mots_cles = %s WHERE d.id = %s AND d.etat = 'actif' "
        "AND EXISTS (SELECT 1 FROM indexation i WHERE i.document_id = d.id AND i.statut = 'termine' AND i.tentative = %s)",
        (titre, resume, mots_cles, document_id, tentative),
    )
    return curseur.rowcount == 1


async def documents_pour_metadonnees(connexion: AsyncConnection, tous: bool) -> list[uuid.UUID]:
    """Documents actifs dont l'indexation est terminée et, sauf `tous`, sans titre généré ; du plus ancien au plus récent."""
    curseur = await connexion.execute(
        "SELECT d.id FROM documents d JOIN indexation i ON i.document_id = d.id "
        "WHERE d.etat = 'actif' AND i.statut = 'termine' AND (%s OR d.titre_genere IS NULL) "
        "ORDER BY d.importe_le, d.id",
        (tous,),
    )
    return [ligne["id"] for ligne in await curseur.fetchall()]


# --------------------------------------------------------------------------- détail, modification (story 2.7a)

CONTRAINTE_MATIERE = "matieres_nom_unique"


class MatiereExistante(Exception):
    """Une autre Matière porte déjà ce nom (casse et accents ignorés)."""


async def document_detail(connexion: AsyncConnection, document_id: uuid.UUID) -> dict | None:
    """Fiche complète d'un Document `actif` ; `None` s'il n'existe pas ou n'est pas `actif`.

    Le nombre de passages en quarantaine ne compte que la tentative courante de l'indexation.
    """
    curseur = await connexion.execute(
        "SELECT d.id, d.nom, d.format, d.taille_octets, d.nb_pages, m.id AS matiere_id, m.nom AS matiere, "
        "d.categorie, d.description, d.importe_le, d.contenu_suspect, i.statut, i.fin_le, "
        f"{COLONNES_SUIVI}, "
        "(SELECT count(*) FROM passages p WHERE p.document_id = d.id AND p.tentative = i.tentative "
        "AND p.quarantaine)::int AS nb_passages_en_quarantaine "
        "FROM documents d JOIN matieres m ON m.id = d.matiere_id "
        "JOIN indexation i ON i.document_id = d.id "
        "WHERE d.id = %s AND d.etat = 'actif'",
        (document_id,),
    )
    ligne = await curseur.fetchone()
    return forme_suivi(ligne) if ligne else None


async def verrouiller_document_actif(connexion: AsyncConnection, document_id: uuid.UUID) -> bool:
    """`FOR NO KEY UPDATE` sur le Document s'il est `actif` : sérialise avec le lot d'indexation en cours
    (qui tient `FOR SHARE`) et avec une suppression ; vrai si le Document existe et est `actif`."""
    curseur = await connexion.execute(
        "SELECT 1 FROM documents WHERE id = %s AND etat = 'actif' FOR NO KEY UPDATE", (document_id,)
    )
    return await curseur.fetchone() is not None


# Colonnes modifiables : table de correspondance fermée (jamais un nom de colonne reçu).
COLONNES_MODIFIABLES = ("nom", "matiere_id", "categorie", "description")


async def modifier_document(connexion: AsyncConnection, document_id: uuid.UUID, valeurs: dict) -> None:
    """Met à jour les seules colonnes de `COLONNES_MODIFIABLES` présentes dans `valeurs` (ne touche ni
    `passages`, ni `indexation`, ni Storage). À appeler après `verrouiller_document_actif`."""
    colonnes = [c for c in COLONNES_MODIFIABLES if c in valeurs]
    if not colonnes:
        return
    affectations = ", ".join(f"{c} = %s" for c in colonnes)
    await connexion.execute(
        f"UPDATE documents SET {affectations} WHERE id = %s AND etat = 'actif'",
        [valeurs[c] for c in colonnes] + [document_id],
    )


async def matiere_avec_compte(connexion: AsyncConnection, matiere_id: uuid.UUID) -> dict | None:
    curseur = await connexion.execute(
        f"SELECT m.id, m.nom, {_NB_DOCUMENTS} FROM matieres m WHERE m.id = %s", (matiere_id,)
    )
    return await curseur.fetchone()


async def renommer_matiere(connexion: AsyncConnection, matiere_id: uuid.UUID, nom: str) -> dict | None:
    """Renomme la Matière (une seule ligne) ; `None` si elle n'existe pas. Lève `MatiereExistante` si une
    AUTRE Matière porte ce nom (index unique sur `matiere_cle(nom)`, sûr sous concurrence). Un même nom (ou
    la même clé : « reseaux » pour « Réseaux ») ne pose pas de conflit avec soi-même. À appeler dans une
    transaction."""
    curseur = await connexion.execute("SELECT nom FROM matieres WHERE id = %s FOR NO KEY UPDATE", (matiere_id,))
    actuelle = await curseur.fetchone()
    if actuelle is None:
        return None
    if actuelle["nom"] != nom:
        try:
            await connexion.execute("UPDATE matieres SET nom = %s WHERE id = %s", (nom, matiere_id))
        except UniqueViolation as exc:
            if exc.diag.constraint_name == CONTRAINTE_MATIERE:
                raise MatiereExistante from None
            raise
    return await matiere_avec_compte(connexion, matiere_id)


# --------------------------------------------------------------------------- quarantaine (story 2.7a)

TAILLE_MAX_TEXTE_QUARANTAINE = 1000


async def passages_en_quarantaine(connexion: AsyncConnection, document_id: uuid.UUID) -> list[dict]:
    """Passages en quarantaine de la tentative courante (texte tronqué à 1 000 caractères), par page."""
    curseur = await connexion.execute(
        "SELECT p.id, p.page, p.section, p.modalite AS nature, left(p.texte, %s) AS texte, "
        "length(p.texte) > %s AS tronque "
        "FROM passages p JOIN indexation i ON i.document_id = p.document_id AND i.tentative = p.tentative "
        "WHERE p.document_id = %s AND p.quarantaine "
        "ORDER BY p.page, p.cree_le, p.id",
        (TAILLE_MAX_TEXTE_QUARANTAINE, TAILLE_MAX_TEXTE_QUARANTAINE, document_id),
    )
    return await curseur.fetchall()


async def etat_document_et_tentative(
    connexion: AsyncConnection, document_id: uuid.UUID
) -> tuple[str, int] | None:
    """(état du Document, tentative courante) en verrouillant le Document (`FOR NO KEY UPDATE`, ce qui
    attend la fin du lot d'indexation en cours) ; `None` si le Document n'existe pas."""
    curseur = await connexion.execute(
        "SELECT d.etat, i.tentative FROM documents d JOIN indexation i ON i.document_id = d.id "
        "WHERE d.id = %s FOR NO KEY UPDATE OF d",
        (document_id,),
    )
    ligne = await curseur.fetchone()
    return (ligne["etat"], ligne["tentative"]) if ligne else None


async def document_du_passage(connexion: AsyncConnection, passage_id: uuid.UUID) -> uuid.UUID | None:
    curseur = await connexion.execute("SELECT document_id FROM passages WHERE id = %s", (passage_id,))
    ligne = await curseur.fetchone()
    return ligne["document_id"] if ligne else None


_CONDITIONS_DECISION = (
    "p.id = %s AND p.document_id = %s AND p.tentative = %s AND p.quarantaine = true "
    # Tentative courante RELUE dans la même requête (le verrou du Document ne verrouille pas `indexation`).
    "AND EXISTS (SELECT 1 FROM indexation i WHERE i.document_id = p.document_id AND i.tentative = p.tentative) "
    "AND EXISTS (SELECT 1 FROM documents d WHERE d.id = p.document_id AND d.etat = 'actif')"
)


async def autoriser_passage(
    connexion: AsyncConnection, document_id: uuid.UUID, passage_id: uuid.UUID, tentative: int
) -> bool:
    """`quarantaine = false` sous les conditions de l'AC (document, tentative courante, en quarantaine,
    Document `actif`) ; faux si zéro ligne."""
    curseur = await connexion.execute(
        f"UPDATE passages p SET quarantaine = false WHERE {_CONDITIONS_DECISION}",
        (passage_id, document_id, tentative),
    )
    return curseur.rowcount == 1


async def retirer_passage(
    connexion: AsyncConnection, document_id: uuid.UUID, passage_id: uuid.UUID, tentative: int
) -> bool:
    """Supprime le passage sous les mêmes conditions ; faux si zéro ligne."""
    curseur = await connexion.execute(
        f"DELETE FROM passages p WHERE {_CONDITIONS_DECISION}",
        (passage_id, document_id, tentative),
    )
    return curseur.rowcount == 1


# --------------------------------------------------------------------------- indexation (story 2.3)

CONTRAINTE_UNE_EN_COURS = "indexation_une_seule_en_cours"
# Document actif : seul état dans lequel l'indexation écrit quoi que ce soit.
_ACTIF = "EXISTS (SELECT 1 FROM documents d WHERE d.id = i.document_id AND d.etat = 'actif')"


class PriseConcurrente(Exception):
    """Une autre indexation est déjà `en_cours` (index unique partiel) : le Document reste `en_attente`."""


async def prendre_indexation(connexion: AsyncConnection, document_id: uuid.UUID) -> int | None:
    """Transition `en_attente` -> `en_cours`, nombre de lignes contrôlé ; renvoie la nouvelle tentative.

    `None` : rien à faire (le Document n'est plus `en_attente`, ou n'est plus `actif`).
    Lève `PriseConcurrente` si une autre indexation est en cours. À appeler dans une transaction.
    """
    try:
        curseur = await connexion.execute(
            "UPDATE indexation i SET statut = 'en_cours', tentative = i.tentative + 1, "
            "dernier_battement = now(), fin_le = NULL, code_erreur = NULL, "
            "pages_total = NULL, pages_traitees = 0 "
            f"WHERE i.document_id = %s AND i.statut = 'en_attente' AND {_ACTIF} "
            "RETURNING i.tentative",
            (document_id,),
        )
    except UniqueViolation as exc:
        if exc.diag.constraint_name == CONTRAINTE_UNE_EN_COURS:
            raise PriseConcurrente from None
        raise
    ligne = await curseur.fetchone()
    if ligne is None:
        return None
    # Le cumul de la taille des images est PAR TENTATIVE : remis à zéro à la prise (colonne de `documents`).
    await connexion.execute(
        "UPDATE documents SET taille_images_octets = 0 WHERE id = %s AND etat = 'actif'", (document_id,)
    )
    return ligne["tentative"]


async def plus_ancien_en_attente(connexion: AsyncConnection) -> uuid.UUID | None:
    curseur = await connexion.execute(
        "SELECT d.id FROM documents d JOIN indexation i ON i.document_id = d.id "
        "WHERE i.statut = 'en_attente' AND d.etat = 'actif' ORDER BY d.importe_le, d.id LIMIT 1"
    )
    ligne = await curseur.fetchone()
    return ligne["id"] if ligne else None


async def battement(connexion: AsyncConnection, document_id: uuid.UUID, tentative: int) -> bool:
    curseur = await connexion.execute(
        "UPDATE indexation i SET dernier_battement = now() "
        f"WHERE i.document_id = %s AND i.tentative = %s AND i.statut = 'en_cours' AND {_ACTIF}",
        (document_id, tentative),
    )
    return curseur.rowcount == 1


async def verrouiller(connexion: AsyncConnection, document_id: uuid.UUID, tentative: int) -> bool:
    """`FOR SHARE` sur le Document et son indexation ; vrai si `actif` et tentative courante `en_cours`.

    Le verrou tient jusqu'à la fin de la transaction : une suppression (verrou exclusif) ou une reprise
    (mise à jour de `indexation`) attend la fin du lot en cours.
    """
    curseur = await connexion.execute(
        "SELECT 1 FROM documents d JOIN indexation i ON i.document_id = d.id "
        "WHERE d.id = %s AND d.etat = 'actif' AND i.statut = 'en_cours' AND i.tentative = %s "
        "FOR SHARE OF d, i",
        (document_id, tentative),
    )
    return await curseur.fetchone() is not None


async def enregistrer_nb_pages(
    connexion: AsyncConnection, document_id: uuid.UUID, tentative: int, nb_pages: int
) -> bool:
    """`nb_pages` et `pages_total` pour la tentative courante ; faux si zéro ligne (tentative dépassée,
    statut autre que `en_cours`, Document non `actif`). `nb_pages` n'est écrit qu'après ce contrôle."""
    curseur = await connexion.execute(
        "UPDATE indexation i SET pages_total = %s "
        f"WHERE i.document_id = %s AND i.tentative = %s AND i.statut = 'en_cours' AND {_ACTIF}",
        (nb_pages, document_id, tentative),
    )
    if curseur.rowcount != 1:
        return False
    await connexion.execute(
        "UPDATE documents SET nb_pages = %s WHERE id = %s AND etat = 'actif'", (nb_pages, document_id)
    )
    return True


async def incrementer_pages_traitees(
    connexion: AsyncConnection, document_id: uuid.UUID, tentative: int
) -> bool:
    """+1 page traitée pour la tentative courante ; faux si zéro ligne (tentative dépassée, non `actif`)."""
    curseur = await connexion.execute(
        "UPDATE indexation i SET pages_traitees = i.pages_traitees + 1 "
        f"WHERE i.document_id = %s AND i.tentative = %s AND i.statut = 'en_cours' AND {_ACTIF}",
        (document_id, tentative),
    )
    return curseur.rowcount == 1


async def inserer_passages(
    connexion: AsyncConnection,
    document_id: uuid.UUID,
    tentative: int,
    modele: str,
    dimension: int,
    passages: list[tuple[int, str, str, str, bool]],
) -> None:
    """Insère des passages : (page, texte, embedding au format texte pgvector `[x,y,…]`, modalité
    `texte` | `visuel`, quarantaine)."""
    async with connexion.cursor() as curseur:
        await curseur.executemany(
            "INSERT INTO passages (document_id, modalite, page, texte, embedding, "
            "modele_embedding, dimension, tentative, quarantaine) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [
                (document_id, modalite, page, texte, embedding, modele, dimension, tentative, quarantaine)
                for page, texte, embedding, modalite, quarantaine in passages
            ],
        )


async def marquer_contenu_suspect(connexion: AsyncConnection, document_id: uuid.UUID) -> None:
    """Signale le Document (au moins un passage en quarantaine vient d'être inséré)."""
    await connexion.execute(
        "UPDATE documents SET contenu_suspect = true WHERE id = %s AND etat = 'actif'", (document_id,)
    )


async def ajouter_taille_images(
    connexion: AsyncConnection, document_id: uuid.UUID, octets: int
) -> None:
    """Cumule la taille de l'image de page déposée pour la tentative en cours."""
    await connexion.execute(
        "UPDATE documents SET taille_images_octets = taille_images_octets + %s "
        "WHERE id = %s AND etat = 'actif'",
        (octets, document_id),
    )


async def recalculer_contenu_suspect(connexion: AsyncConnection, document_id: uuid.UUID) -> None:
    """`contenu_suspect` d'après les passages de la tentative COURANTE de l'indexation seulement (à `termine` :
    la tentative terminée ; après un échec sans passage : `false` ; pendant une réindexation, les passages
    conservés d'une tentative antérieure ne comptent pas)."""
    await connexion.execute(
        "UPDATE documents SET contenu_suspect = EXISTS "
        "(SELECT 1 FROM passages p JOIN indexation i ON i.document_id = p.document_id AND i.tentative = p.tentative "
        "WHERE p.document_id = documents.id AND p.quarantaine) "
        "WHERE id = %s AND etat = 'actif'",
        (document_id,),
    )


async def terminer_indexation(connexion: AsyncConnection, document_id: uuid.UUID, tentative: int) -> bool:
    """`termine` (`fin_le` posée, `code_erreur` nul, `reprises` à 0, progression complète) pour la tentative courante ; faux si zéro ligne."""
    curseur = await connexion.execute(
        "UPDATE indexation i SET statut = 'termine', fin_le = now(), code_erreur = NULL, reprises = 0, "
        "pages_traitees = COALESCE(i.pages_total, i.pages_traitees) "
        f"WHERE i.document_id = %s AND i.tentative = %s AND i.statut = 'en_cours' AND {_ACTIF}",
        (document_id, tentative),
    )
    return curseur.rowcount == 1


async def supprimer_passages_autres_tentatives(
    connexion: AsyncConnection, document_id: uuid.UUID, tentative: int
) -> None:
    await connexion.execute(
        "DELETE FROM passages WHERE document_id = %s AND tentative <> %s", (document_id, tentative)
    )


async def echouer_indexation(
    connexion: AsyncConnection, document_id: uuid.UUID, tentative: int, code: str
) -> bool:
    curseur = await connexion.execute(
        "UPDATE indexation i SET statut = 'echec', fin_le = now(), code_erreur = %s "
        f"WHERE i.document_id = %s AND i.tentative = %s AND i.statut = 'en_cours' AND {_ACTIF}",
        (code, document_id, tentative),
    )
    return curseur.rowcount == 1


async def supprimer_tous_les_passages(connexion: AsyncConnection, document_id: uuid.UUID) -> None:
    """Tous les passages du Document, toutes tentatives (état `echec` : plus rien n'est interrogeable)."""
    await connexion.execute("DELETE FROM passages WHERE document_id = %s", (document_id,))


_PERIME = (
    "i.statut = 'en_cours' "
    "AND COALESCE(i.dernier_battement, '-infinity'::timestamptz) < now() - make_interval(secs => %s)"
)


async def reprendre_battements_perimes(
    connexion: AsyncConnection, secondes: float, tentatives_max: int
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """Indexations `en_cours` au battement périmé (Documents `actif` seulement).

    Celles qui ont déjà subi `tentatives_max - 1` reprises consécutives (`reprises`, et non `tentative`,
    qui ne diminue jamais) passent à `echec` (`ERREUR_INTERNE`) et leurs passages sont supprimés ; les
    autres repassent `en_attente` avec une reprise de plus. Renvoie (reprises, abandonnées).
    """
    curseur = await connexion.execute(
        "UPDATE indexation i SET statut = 'echec', code_erreur = 'ERREUR_INTERNE', fin_le = now() "
        f"WHERE {_PERIME} AND i.reprises + 1 >= %s AND {_ACTIF} RETURNING i.document_id",
        (secondes, tentatives_max),
    )
    abandonnees = [ligne["document_id"] for ligne in await curseur.fetchall()]
    for document_id in abandonnees:
        await supprimer_tous_les_passages(connexion, document_id)
        await recalculer_contenu_suspect(connexion, document_id)  # plus aucun passage : `false`
    curseur = await connexion.execute(
        "UPDATE indexation i SET statut = 'en_attente', reprises = i.reprises + 1 "
        f"WHERE {_PERIME} AND {_ACTIF} "
        "RETURNING i.document_id",
        (secondes,),
    )
    return [ligne["document_id"] for ligne in await curseur.fetchall()], abandonnees


async def relancer_indexation(connexion: AsyncConnection, document_id: uuid.UUID) -> bool:
    """Transition conditionnelle `echec` ou `termine` -> `en_attente` (Document `actif`) ; `tentative` n'est
    jamais touchée (la prise suivante l'incrémente) et les passages existants sont conservés : ils ne sont
    remplacés qu'au `termine` de la nouvelle tentative (ou supprimés si elle échoue).

    Le code d'erreur est effacé, les reprises et la progression remises à zéro. Faux si zéro ligne (en
    attente, en cours, absent).
    """
    curseur = await connexion.execute(
        "UPDATE indexation i SET statut = 'en_attente', code_erreur = NULL, reprises = 0, "
        "pages_total = NULL, pages_traitees = 0 "
        f"WHERE i.document_id = %s AND i.statut IN ('echec', 'termine') AND {_ACTIF}",
        (document_id,),
    )
    return curseur.rowcount == 1


async def existe_en_attente(connexion: AsyncConnection) -> bool:
    curseur = await connexion.execute(
        "SELECT 1 FROM indexation i WHERE i.statut = 'en_attente' AND "
        f"{_ACTIF} LIMIT 1"
    )
    return await curseur.fetchone() is not None


async def version_vector(connexion: AsyncConnection) -> str | None:
    curseur = await connexion.execute(
        "select extversion from pg_extension where extname = 'vector'"
    )
    ligne = await curseur.fetchone()
    return ligne["extversion"] if ligne else None


# --------------------------------------------------------------------------- suppression (story 2.8)


async def verrouiller_pour_suppression(connexion: AsyncConnection, document_id: uuid.UUID) -> str | None:
    """`SELECT … FOR UPDATE` du Document (attend la fin du lot d'indexation qui tient `FOR SHARE`) ; renvoie
    son état (`actif` ou `suppression_en_cours`), `None` s'il n'existe pas."""
    curseur = await connexion.execute("SELECT etat FROM documents WHERE id = %s FOR UPDATE", (document_id,))
    ligne = await curseur.fetchone()
    return ligne["etat"] if ligne else None


async def marquer_suppression_en_cours(connexion: AsyncConnection, document_id: uuid.UUID) -> bool:
    curseur = await connexion.execute(
        "UPDATE documents SET etat = 'suppression_en_cours' WHERE id = %s AND etat = 'actif'", (document_id,)
    )
    return curseur.rowcount == 1


async def supprimer_indexation(connexion: AsyncConnection, document_id: uuid.UUID) -> None:
    """Supprime la ligne `indexation` : libère aussi le créneau `en_cours` (index unique partiel global)."""
    await connexion.execute("DELETE FROM indexation WHERE document_id = %s", (document_id,))


async def supprimer_ligne_document(connexion: AsyncConnection, document_id: uuid.UUID) -> bool:
    """Dernière étape : supprime la ligne `documents` (le hash redevient importable) ; seulement si elle est
    encore `suppression_en_cours`. Passages et indexation ont déjà disparu (cascade en filet de sécurité)."""
    curseur = await connexion.execute(
        "DELETE FROM documents WHERE id = %s AND etat = 'suppression_en_cours'", (document_id,)
    )
    return curseur.rowcount == 1


async def ids_en_suppression(connexion: AsyncConnection) -> list[uuid.UUID]:
    curseur = await connexion.execute(
        "SELECT id FROM documents WHERE etat = 'suppression_en_cours' ORDER BY importe_le, id"
    )
    return [ligne["id"] for ligne in await curseur.fetchall()]


async def lire_passages_pour_extrait(connexion: AsyncConnection, passage_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict]:
    """Texte et nom de Matière des passages demandés (story 3.8), clés = identifiants trouvés.

    Seuls les passages d'un Document `actif` sont rendus : un passage d'un Document en cours de suppression ou supprimé
    est absent du résultat."""
    if not passage_ids:
        return {}
    curseur = await connexion.execute(
        "SELECT p.id, p.texte, m.nom AS matiere "
        "FROM passages p JOIN documents d ON d.id = p.document_id JOIN matieres m ON m.id = d.matiere_id "
        "WHERE p.id = ANY(%s) AND d.etat = 'actif'",
        (list(passage_ids),),
    )
    return {ligne["id"]: ligne for ligne in await curseur.fetchall()}


async def documents_non_actifs(connexion: AsyncConnection, document_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Parmi `document_ids`, ceux dont la ligne est absente ou n'est pas `actif` (suppression en cours) : story 3.14."""
    if not document_ids:
        return set()
    curseur = await connexion.execute(
        "SELECT u.id FROM unnest(%s::uuid[]) AS u(id) "
        "WHERE NOT EXISTS (SELECT 1 FROM documents d WHERE d.id = u.id AND d.etat = 'actif')",
        (list(set(document_ids)),),
    )
    return {ligne["id"] for ligne in await curseur.fetchall()}


async def lire_pages_citees(
    connexion: AsyncConnection, document_ids: list[uuid.UUID], pages: list[int], passage_ids: list[uuid.UUID | None]
) -> list[dict]:
    """Rendu de page et description des triplets (Document, page, passage cité) demandés (story 3.10), UNE requête.

    `document_ids[i]`, `pages[i]` et `passage_ids[i]` vont ensemble. Seuls les Documents `actif` dont l'indexation est
    `termine` sont rendus. `image_disponible` : MÊMES conditions que la route d'image (page <= `nb_pages`) sans lire le
    Storage. `description` : texte d'un passage `visuel` de cette page, tentative courante, JAMAIS en quarantaine (filtre
    dans la sous-requête : le texte suspect n'est pas lu) ; le passage cité (`passage_id`) est préféré s'il est
    éligible, sinon le plus ancien (`cree_le`, `id` : choix déterministe)."""
    curseur = await connexion.execute(
        "SELECT d.id AS document_id, c.page, c.passage_id, "
        "(d.nb_pages IS NOT NULL AND c.page <= d.nb_pages) AS image_disponible, "
        "(SELECT p.texte FROM passages p "
        "WHERE p.document_id = d.id AND p.page = c.page AND p.modalite = 'visuel' AND NOT p.quarantaine "
        "AND p.tentative = i.tentative "
        "ORDER BY (p.id = c.passage_id) DESC NULLS LAST, p.cree_le, p.id LIMIT 1) AS description "
        "FROM unnest(%s::uuid[], %s::int[], %s::uuid[]) AS c(document_id, page, passage_id) "
        "JOIN documents d ON d.id = c.document_id "
        "JOIN indexation i ON i.document_id = d.id AND i.statut = 'termine' "
        "WHERE d.etat = 'actif'",
        (document_ids, pages, passage_ids),
    )
    return await curseur.fetchall()


# --------------------------------------------------------------------------- lectures agrégées (stories 6.4 et 6.5)


async def compter_par_statut(connexion: AsyncConnection) -> dict[str, int]:
    """Nombre de Documents `actif` par statut d'indexation, en UNE requête (un statut absent vaut 0 côté service)."""
    curseur = await connexion.execute(
        "SELECT i.statut, count(*)::int AS n FROM documents d JOIN indexation i ON i.document_id = d.id "
        "WHERE d.etat = 'actif' GROUP BY i.statut"
    )
    return {ligne["statut"]: ligne["n"] for ligne in await curseur.fetchall()}


async def lister_activite_recente(connexion: AsyncConnection, limite: int) -> list[dict]:
    """Derniers Documents `actif` par date de dernière activité (import, battement ou fin d'indexation la plus récente)."""
    curseur = await connexion.execute(
        "SELECT d.id, d.nom, i.statut, GREATEST(d.importe_le, i.fin_le, i.dernier_battement) AS date "
        "FROM documents d JOIN indexation i ON i.document_id = d.id "
        "WHERE d.etat = 'actif' ORDER BY date DESC, d.id DESC LIMIT %s",
        (limite,),
    )
    return await curseur.fetchall()


async def lister_termines_avant(connexion: AsyncConnection, instant: datetime) -> list[dict]:
    """Documents `actif` dont l'indexation s'est terminée (`termine`) strictement avant `instant`."""
    curseur = await connexion.execute(
        "SELECT d.id, d.nom, m.nom AS matiere FROM documents d "
        "JOIN matieres m ON m.id = d.matiere_id JOIN indexation i ON i.document_id = d.id "
        "WHERE d.etat = 'actif' AND i.statut = 'termine' AND i.fin_le < %s "
        "ORDER BY matiere_cle(d.nom), d.id",
        (instant,),
    )
    return await curseur.fetchall()


async def lire_noms_documents(connexion: AsyncConnection, document_ids: list[uuid.UUID]) -> list[dict]:
    """Nom du Document et nom courant de sa Matière, pour les Documents `actif` parmi `document_ids` (un seul appel)."""
    if not document_ids:
        return []
    curseur = await connexion.execute(
        "SELECT d.id, d.nom, m.nom AS matiere FROM documents d JOIN matieres m ON m.id = d.matiere_id "
        "WHERE d.etat = 'actif' AND d.id = ANY(%s)",
        (document_ids,),
    )
    return await curseur.fetchall()


async def lire_noms_matieres(connexion: AsyncConnection, matiere_ids: list[uuid.UUID]) -> list[dict]:
    """Nom courant des Matières parmi `matiere_ids` (un seul appel)."""
    if not matiere_ids:
        return []
    curseur = await connexion.execute("SELECT id, nom FROM matieres WHERE id = ANY(%s)", (matiere_ids,))
    return await curseur.fetchall()


async def page_joignable(connexion: AsyncConnection, document_id: uuid.UUID, page: int) -> bool:
    """Vision au moment de la réponse : vrai si le Document est `actif` et qu'AUCUN passage de la page n'est en quarantaine
    (tentative d'indexation courante seulement, comme les autres lectures de quarantaine)."""
    curseur = await connexion.execute(
        """
        SELECT d.etat = 'actif'
               AND NOT EXISTS (
                   SELECT 1 FROM passages p JOIN indexation i ON i.document_id = p.document_id AND i.tentative = p.tentative
                   WHERE p.document_id = d.id AND p.page = %s AND p.quarantaine
               ) AS joignable
        FROM documents d WHERE d.id = %s
        """,
        (page, document_id),
    )
    ligne = await curseur.fetchone()
    return bool(ligne and ligne["joignable"])
