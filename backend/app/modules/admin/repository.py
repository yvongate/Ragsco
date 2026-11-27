"""Accès SQL du module `admin` (story 6.1) : SEUL écrivain de `compteurs_agreges` et `compteurs_profil` (AR-9).

Incréments atomiques `INSERT … ON CONFLICT DO UPDATE SET n = n + 1`, dans la transaction de l'appelant. Aucune fonction ne
décrémente, ne recalcule ni ne supprime (compteurs append-only, AR-10) ; aucune ne lit `sessions`, `messages` ni
`sources_citees` ; aucun texte libre n'est accepté."""

import uuid
from datetime import date

from psycopg import AsyncConnection


async def incrementer_agrege(
    connexion: AsyncConnection, type_evenement: str, matiere_id: uuid.UUID, document_id: uuid.UUID
) -> None:
    """Ajoute 1 à la ligne `(jour UTC courant, type, matière, document)` ; la crée à 1 au premier passage. Le jour est celui de
    la base (UTC). La ligne reste verrouillée jusqu'à la fin de la transaction : les incréments d'une même clé s'exécutent
    l'un après l'autre, aucun n'est perdu."""
    await connexion.execute(
        "INSERT INTO compteurs_agreges AS c (jour_utc, type, matiere_id, document_id, n) "
        "VALUES ((now() AT TIME ZONE 'utc')::date, %s, %s, %s, 1) "
        "ON CONFLICT (jour_utc, type, matiere_id, document_id) DO UPDATE SET n = c.n + 1",
        (type_evenement, matiere_id, document_id),
    )


async def incrementer_profil(connexion: AsyncConnection, profil_id: uuid.UUID) -> None:
    """Ajoute 1 au total à vie de questions du profil (ligne créée au premier passage). Aucune date."""
    await connexion.execute(
        "INSERT INTO compteurs_profil AS c (profil_id, nb_questions) VALUES (%s, 1) "
        "ON CONFLICT (profil_id) DO UPDATE SET nb_questions = c.nb_questions + 1",
        (profil_id,),
    )


async def totaux_questions(connexion: AsyncConnection, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    """Totaux à vie de questions des profils `ids`, en UNE requête (aucune requête par ligne) ; un profil sans ligne est absent."""
    if not ids:
        return {}
    curseur = await connexion.execute(
        "SELECT profil_id, nb_questions FROM compteurs_profil WHERE profil_id = ANY(%s)", (ids,)
    )
    return {ligne["profil_id"]: int(ligne["nb_questions"]) for ligne in await curseur.fetchall()}


# --------------------------------------------------------------------------- lectures agrégées (stories 6.4 et 6.5)
#
# Lecture seule de `compteurs_agreges` UNIQUEMENT (jamais `sessions`, `messages`, `sources_citees` ni `passages`). Les jours sont
# ceux de la base en UTC ; la clé primaire commence par `jour_utc` : les filtres de période parcourent un intervalle d'index.

async def jours_de_reference(connexion: AsyncConnection) -> tuple[date, date | None]:
    """(jour UTC courant de la base, premier jour comptabilisé du service tous types confondus ou `None`)."""
    curseur = await connexion.execute(
        "SELECT (now() AT TIME ZONE 'utc')::date AS aujourdhui, (SELECT min(jour_utc) FROM compteurs_agreges) AS premier"
    )
    ligne = await curseur.fetchone()
    return ligne["aujourdhui"], ligne["premier"]


async def totaux_par_type(connexion: AsyncConnection, types: list[str], depuis: date | None = None) -> dict[str, int]:
    """Somme de `n` par type d'événement, depuis le jour `depuis` inclus (tout l'historique si `None`)."""
    curseur = await connexion.execute(
        "SELECT type, coalesce(sum(n), 0)::bigint AS n FROM compteurs_agreges "
        "WHERE type = ANY(%s) AND (%s::date IS NULL OR jour_utc >= %s::date) GROUP BY type",
        (types, depuis, depuis),
    )
    return {ligne["type"]: int(ligne["n"]) for ligne in await curseur.fetchall()}


async def serie_par_jour(connexion: AsyncConnection, type_evenement: str, depuis: date) -> dict[date, int]:
    """`{jour: n}` du type depuis le jour `depuis` inclus ; les jours sans ligne sont absents (complétés par le service)."""
    curseur = await connexion.execute(
        "SELECT jour_utc, sum(n)::bigint AS n FROM compteurs_agreges WHERE type = %s AND jour_utc >= %s GROUP BY jour_utc",
        (type_evenement, depuis),
    )
    return {ligne["jour_utc"]: int(ligne["n"]) for ligne in await curseur.fetchall()}


async def classement_matieres(connexion: AsyncConnection, depuis: date, sentinelle: uuid.UUID) -> list[tuple[uuid.UUID, int]]:
    """Questions par Matière (`question_matiere`) depuis `depuis`, hors sentinelle, nombre décroissant."""
    curseur = await connexion.execute(
        "SELECT matiere_id, sum(n)::bigint AS n FROM compteurs_agreges "
        "WHERE type = 'question_matiere' AND jour_utc >= %s AND matiere_id <> %s GROUP BY matiere_id ORDER BY n DESC",
        (depuis, sentinelle),
    )
    return [(ligne["matiere_id"], int(ligne["n"])) for ligne in await curseur.fetchall()]


async def classement_documents(connexion: AsyncConnection, depuis: date, sentinelle: uuid.UUID) -> list[tuple[uuid.UUID, int]]:
    """Citations par Document (`document_cite`) depuis `depuis`, hors sentinelle, nombre décroissant."""
    curseur = await connexion.execute(
        "SELECT document_id, sum(n)::bigint AS n FROM compteurs_agreges "
        "WHERE type = 'document_cite' AND jour_utc >= %s AND document_id <> %s GROUP BY document_id ORDER BY n DESC",
        (depuis, sentinelle),
    )
    return [(ligne["document_id"], int(ligne["n"])) for ligne in await curseur.fetchall()]
