"""Accès SQL du module `guardrails` : SEUL écrivain de `limites_debit` et de `evenements_garde_fous` (AR-9).

Aucune valeur en clair : la clé d'un compteur est un condensé salé (jamais une adresse IP ni un identifiant de compte) et
une ligne d'événement ne porte que `(type, motif, jour)`."""

from dataclasses import dataclass
from datetime import date, datetime

from psycopg import AsyncConnection


@dataclass(frozen=True)
class Compteur:
    n: int
    debut: datetime
    maintenant: datetime


async def incrementer_compteur(connexion: AsyncConnection, cle: str, fenetre_secondes: int) -> Compteur:
    """Incrément atomique à fenêtre fixe (`INSERT … ON CONFLICT DO UPDATE`).

    La ligne reste verrouillée jusqu'à la fin de la transaction, ce qui sérialise les incréments d'une même clé : jamais plus
    de `limite` valeurs `n <= limite` ne sont rendues dans une fenêtre, même en parallèle.
    """
    curseur = await connexion.execute(
        """
        INSERT INTO limites_debit AS l (cle, debut, n) VALUES (%(cle)s, now(), 1)
        ON CONFLICT (cle) DO UPDATE SET
            n = CASE WHEN l.debut <= now() - make_interval(secs => %(fenetre)s)
                     THEN 1 ELSE l.n + 1 END,
            debut = CASE WHEN l.debut <= now() - make_interval(secs => %(fenetre)s)
                         THEN now() ELSE l.debut END
        RETURNING n, debut, now() AS maintenant
        """,
        {"cle": cle, "fenetre": fenetre_secondes},
    )
    ligne = await curseur.fetchone()
    return Compteur(ligne["n"], ligne["debut"], ligne["maintenant"])


async def purger_expirees(connexion: AsyncConnection, age_secondes: float, lot: int) -> int:
    """Supprime au plus `lot` lignes dont la fenêtre a débuté il y a plus de `age_secondes` (au moins 2 fenêtres de la plus
    longue limite) ; renvoie le nombre de lignes supprimées. La rétention complète relève de la story 5.10."""
    curseur = await connexion.execute(
        "DELETE FROM limites_debit WHERE cle IN (SELECT cle FROM limites_debit "
        "WHERE debut < now() - make_interval(secs => %s) LIMIT %s FOR UPDATE SKIP LOCKED)",
        (age_secondes, lot),
    )
    return curseur.rowcount


async def annuler_increment(connexion: AsyncConnection, cle: str) -> None:
    await connexion.execute("UPDATE limites_debit SET n = greatest(n - 1, 0) WHERE cle = %s", (cle,))


TACHES_PURGE = ("purger_evenements_garde_fous", "purger_limites_debit")  # noms des tâches `pg_cron` (migration 0024)


@dataclass(frozen=True)
class LecturePlanification:
    """Ce que le rôle applicatif voit de `pg_cron` : `installe` (la fonction `cron.schedule` existe, lisible dans le catalogue par
    tous), `taches` (noms des tâches de purge visibles dans `cron.job`) et `lignes_visibles` (nombre de lignes de `cron.job`
    visibles). `cron.job` peut être filtré par une politique de sécurité (`username = current_user` sur Supabase) : zéro ligne
    visible ne prouve pas l'absence de tâche."""

    installe: bool
    taches: tuple[str, ...]
    lignes_visibles: int


async def lire_taches_purge(connexion: AsyncConnection) -> LecturePlanification:
    """Lit `pg_cron` : présence (catalogue), puis `cron.job`. Lève une erreur de base si `cron.job` existe mais n'est pas lisible
    par le rôle applicatif (droit refusé) : l'appelant la traite comme « non vérifiable »."""
    curseur = await connexion.execute(
        "SELECT EXISTS (SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
        "WHERE n.nspname = 'cron' AND p.proname = 'schedule') AS installe"
    )
    if not (await curseur.fetchone())["installe"]:  # catalogue lisible par tous : l'absence de `pg_cron` est certaine
        return LecturePlanification(False, (), 0)
    curseur = await connexion.execute(
        "SELECT count(*) AS lignes, coalesce(array_agg(jobname) FILTER (WHERE jobname = ANY(%s)), '{}') AS taches FROM cron.job",
        (list(TACHES_PURGE),),
    )
    ligne = await curseur.fetchone()
    return LecturePlanification(True, tuple(ligne["taches"]), ligne["lignes"])


async def inserer_evenement(connexion: AsyncConnection, type_evenement: str, motif: str | None) -> None:
    """UNE ligne `(type, motif, jour)` ; `jour` vient du défaut de la table (date UTC)."""
    await connexion.execute(
        "INSERT INTO evenements_garde_fous (type, motif) VALUES (%s, %s)", (type_evenement, motif)
    )


async def agreger_evenements(connexion: AsyncConnection, du: date, au: date) -> list[tuple[str, str | None, int]]:
    """Nombre de lignes par `(type, motif)` dont `jour` est dans `[du, au]` (bornes incluses), en UNE requête groupée sur l'index
    `(jour, type)`. Lecture seule : aucune ligne brute, aucun identifiant n'est rendu."""
    curseur = await connexion.execute(
        "SELECT type, motif, count(*)::bigint AS n FROM evenements_garde_fous "
        "WHERE jour BETWEEN %s AND %s GROUP BY type, motif",
        (du, au),
    )
    return [(ligne["type"], ligne["motif"], int(ligne["n"])) for ligne in await curseur.fetchall()]
