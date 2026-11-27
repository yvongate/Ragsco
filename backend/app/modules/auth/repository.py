"""Accès SQL du module auth (seul écrivain de `profils`) ; le compteur de création relève de `guardrails` (story 5.2)."""

import uuid
from datetime import datetime

from psycopg import AsyncConnection
from psycopg.errors import UniqueViolation

from app.modules.auth.schemas import ModeAffichage

INDEX_ADMINISTRATEUR = "profils_un_seul_administrateur"
COLONNES_PROFIL = (
    "id, email, nom, actif, role, mode_affichage, information_vue_le IS NOT NULL AS information_vue"
)


async def lire_profil(connexion: AsyncConnection, id_profil: uuid.UUID) -> dict | None:
    """Lit un profil sans rien écrire ; None s'il n'existe pas."""
    curseur = await connexion.execute(
        f"SELECT {COLONNES_PROFIL} FROM profils WHERE id = %s", (id_profil,)
    )
    return await curseur.fetchone()


async def toucher_connexion(connexion: AsyncConnection, id_profil: uuid.UUID) -> dict | None:
    """Met à jour `derniere_connexion` (UTC) d'un profil existant et actif, de façon atomique.

    None s'il n'existe pas ou s'il est désactivé (le service distingue les deux cas).
    L'e-mail et le nom déjà stockés ne sont jamais modifiés.
    """
    curseur = await connexion.execute(
        f"UPDATE profils SET derniere_connexion = now() WHERE id = %s AND actif RETURNING {COLONNES_PROFIL}",
        (id_profil,),
    )
    return await curseur.fetchone()


async def modifier_mode_affichage(
    connexion: AsyncConnection, id_profil: uuid.UUID, mode: ModeAffichage
) -> dict | None:
    """Met à jour `mode_affichage` d'un profil actif en une seule requête ; None si aucune ligne."""
    curseur = await connexion.execute(
        f"UPDATE profils SET mode_affichage = %s WHERE id = %s AND actif RETURNING {COLONNES_PROFIL}",
        (mode, id_profil),
    )
    return await curseur.fetchone()


async def marquer_information_vue(connexion: AsyncConnection, id_profil: uuid.UUID) -> bool:
    """Enregistre la date de vue une seule fois ; faux si le profil est absent ou désactivé.

    Un second appel ne modifie pas la date (clause `information_vue_le IS NULL`) mais réussit.
    """
    curseur = await connexion.execute(
        "UPDATE profils SET information_vue_le = now() WHERE id = %s AND actif AND information_vue_le IS NULL",
        (id_profil,),
    )
    if curseur.rowcount:
        return True
    curseur = await connexion.execute("SELECT 1 FROM profils WHERE id = %s AND actif", (id_profil,))
    return await curseur.fetchone() is not None


class AdministrateurExistant(Exception):
    """Un administrateur existe déjà (index unique partiel sur `role`)."""


async def creer_profil(
    connexion: AsyncConnection,
    id_profil: uuid.UUID,
    email: str,
    nom: str | None,
    role: str = "etudiant",
) -> dict | None:
    """Insère le profil ; None si un autre appel l'a créé entre-temps (aucune erreur).

    Lève `AdministrateurExistant` si `role` est « administrateur » et qu'il y en a déjà un
    (y compris créé simultanément) ; l'insertion est alors annulée sans abîmer la transaction.
    """
    try:
        async with connexion.transaction():  # point de sauvegarde
            curseur = await connexion.execute(
                "INSERT INTO profils (id, email, nom, role, derniere_connexion) "
                "VALUES (%s, %s, %s, %s, now()) "
                f"ON CONFLICT (id) DO NOTHING RETURNING {COLONNES_PROFIL}",
                (id_profil, email, nom, role),
            )
            return await curseur.fetchone()
    except UniqueViolation as exc:
        if exc.diag.constraint_name == INDEX_ADMINISTRATEUR:
            raise AdministrateurExistant from None
        raise


# --------------------------------------------------------------------------- liste et statut des comptes (stories 6.2 et 6.3)

COLONNES_COMPTE = "id, email, nom, actif, derniere_connexion, role = 'administrateur' AS est_administrateur"
# Clé de tri : (expression SQL, type SQL de la valeur du curseur).
CLES_TRI_COMPTES = {
    "adresse": ("lower(email)", "text"),
    "derniere_connexion": ("derniere_connexion", "timestamptz"),
}


def echapper_like(texte: str) -> str:
    """Barre oblique inverse, `%` et `_` deviennent du texte littéral dans un LIKE (ESCAPE barre oblique)."""
    return texte.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def lister_comptes(
    connexion: AsyncConnection,
    *,
    tri: str,
    sens: str,
    q: str,
    apres: tuple[str | datetime | None, uuid.UUID] | None,
    limite: int,
) -> list[dict]:
    """Comptes triés par (clé, identifiant), après le curseur `apres` ; sans connexion toujours en dernier. Chaque ligne porte
    `cle` (valeur de tri brute, pour construire le curseur suivant). Aucune colonne de rôle autre que `est_administrateur`."""
    expression, type_sql = CLES_TRI_COMPTES[tri]
    ordre = "ASC" if sens == "asc" else "DESC"
    comparateur = ">" if sens == "asc" else "<"
    conditions: list[str] = []
    params: list = []
    if q:
        conditions.append(
            "(lower(unaccent_immuable(email)) LIKE '%%' || lower(unaccent_immuable(%s)) || '%%' ESCAPE '\\' "
            "OR lower(unaccent_immuable(coalesce(nom, ''))) LIKE '%%' || lower(unaccent_immuable(%s)) || '%%' ESCAPE '\\')"
        )
        motif = echapper_like(q)
        params += [motif, motif]
    if apres is not None:
        cle, identifiant = apres
        if cle is None:  # déjà parmi les comptes sans connexion : seuls les suivants restent
            conditions.append(f"({expression} IS NULL AND id {comparateur} %s)")
            params.append(identifiant)
        else:
            conditions.append(
                f"(({expression} IS NOT NULL AND ({expression}, id) {comparateur} (%s::{type_sql}, %s)) OR {expression} IS NULL)"
            )
            params += [cle, identifiant]
    params.append(limite)
    where = f"WHERE {' AND '.join(conditions)} " if conditions else ""
    curseur = await connexion.execute(
        f"SELECT {COLONNES_COMPTE}, {expression} AS cle FROM profils {where}"
        f"ORDER BY {expression} {ordre} NULLS LAST, id {ordre} LIMIT %s",
        params,
    )
    return await curseur.fetchall()


async def lire_compte_pour_maj(connexion: AsyncConnection, id_profil: uuid.UUID) -> dict | None:
    """Compte verrouillé jusqu'à la fin de la transaction (deux changements simultanés s'exécutent l'un après l'autre)."""
    curseur = await connexion.execute(
        f"SELECT {COLONNES_COMPTE} FROM profils WHERE id = %s FOR NO KEY UPDATE", (id_profil,)
    )
    return await curseur.fetchone()


async def ecrire_actif(connexion: AsyncConnection, id_profil: uuid.UUID, actif: bool) -> dict | None:
    """SEULE écriture de `profils.actif` ; renvoie le compte à jour."""
    curseur = await connexion.execute(
        f"UPDATE profils SET actif = %s WHERE id = %s RETURNING {COLONNES_COMPTE}", (actif, id_profil)
    )
    return await curseur.fetchone()


async def compter_etudiants(connexion: AsyncConnection) -> dict:
    """Comptes Étudiants (hors Administrateur) : total et désactivés, en UNE requête."""
    curseur = await connexion.execute(
        "SELECT count(*)::int AS inscrits, (count(*) FILTER (WHERE NOT actif))::int AS desactives "
        "FROM profils WHERE role = 'etudiant'"
    )
    return await curseur.fetchone()


# --------------------------------------------------------------------------- suppression de compte (story 8.1)


async def lire_profil_pour_suppression(connexion: AsyncConnection, id_profil: uuid.UUID) -> dict | None:
    """Profil verrouillé jusqu'à la fin de la transaction (deux suppressions simultanées s'exécutent l'une après l'autre) :
    `{actif, role}` seulement, jamais l'e-mail ni le nom. None s'il n'existe pas (déjà supprimé)."""
    curseur = await connexion.execute("SELECT actif, role FROM profils WHERE id = %s FOR UPDATE", (id_profil,))
    return await curseur.fetchone()


async def supprimer_profil(connexion: AsyncConnection, id_profil: uuid.UUID) -> bool:
    """SEULE suppression de `profils` (droit `DELETE` de la migration 0026) ; toujours filtrée par l'identifiant. Les Sessions
    (messages, Sources citées, résumé) et `compteurs_profil` disparaissent par `ON DELETE CASCADE`."""
    curseur = await connexion.execute("DELETE FROM profils WHERE id = %s", (id_profil,))
    return curseur.rowcount > 0
