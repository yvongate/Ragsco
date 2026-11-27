"""Exécuteur de migrations : `python -m app.migrate`.

Fichiers `backend/migrations/NNNN_nom.sql`, appliqués dans l'ordre, une transaction par
fichier. Chaque version appliquée est enregistrée avec la somme de contrôle de son fichier.
Un verrou consultatif empêche deux exécutions simultanées d'appliquer la même migration.

Se connecte avec DATABASE_URL_MIGRATIONS (rôle propriétaire), jamais avec DATABASE_URL.

Garde de production (story 8.5) : avec `ENV=production`, l'exécuteur affiche le nom d'hôte cible (jamais le mot de passe), exige
`--confirmer-production <identifiant-du-projet>` égal à l'identifiant lu dans l'URL, et refuse SANS RIEN APPLIQUER ni se connecter si
l'argument manque, s'il diffère, ou si l'URL est celle d'un projet de développement connu (`--projet-developpement`, variable
`PROJETS_DEVELOPPEMENT`). Hors production, le comportement est inchangé.
"""

import argparse
import hashlib
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

import psycopg

DOSSIER_PAR_DEFAUT = Path(__file__).resolve().parent.parent / "migrations"
# Clé arbitraire mais fixe du verrou consultatif de session.
CLE_VERROU = 7_262_001
DELAI_VERROU_DEFAUT = 60.0
_MOTIF_FICHIER = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")

CREATION_TABLE = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     text PRIMARY KEY,
    nom         text NOT NULL,
    somme       text NOT NULL,
    appliquee_le timestamptz NOT NULL DEFAULT now()
)
"""

# La table vit dans `public` : sur Supabase l'API publique l'exposerait sans RLS. Idempotent, rejoué à chaque lancement
# (les rôles `anon` et `authenticated` n'existent pas sur une base locale : d'où le test d'existence).
SECURISATION_TABLE = """
ALTER TABLE schema_migrations ENABLE ROW LEVEL SECURITY;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON TABLE schema_migrations FROM anon;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON TABLE schema_migrations FROM authenticated;
    END IF;
END
$$;
"""


class ErreurMigration(Exception):
    pass


@dataclass(frozen=True)
class Migration:
    version: str
    nom: str
    sql: str
    somme: str


def _somme(contenu: bytes) -> str:
    # Fins de ligne normalisées : le résultat ne dépend pas de l'autocrlf de git.
    return hashlib.sha256(contenu.replace(b"\r\n", b"\n")).hexdigest()


def lister_migrations(dossier: Path) -> list[Migration]:
    if not dossier.is_dir():
        raise ErreurMigration(f"Dossier de migrations introuvable : {dossier}")
    migrations: list[Migration] = []
    for chemin in sorted(dossier.iterdir()):
        if chemin.suffix.lower() == ".sql" and chemin.suffix != ".sql":
            raise ErreurMigration(f"Extension à écrire en minuscules (.sql) : {chemin.name}")
        if chemin.suffix != ".sql":
            continue
        correspondance = _MOTIF_FICHIER.match(chemin.name)
        if not correspondance:
            raise ErreurMigration(f"Nom de fichier de migration invalide : {chemin.name}")
        contenu = chemin.read_bytes()
        try:
            texte = contenu.decode("utf-8")
        except UnicodeDecodeError:
            raise ErreurMigration(f"Fichier non encodé en UTF-8 : {chemin.name}") from None
        migrations.append(Migration(correspondance.group(1), chemin.name, texte, _somme(contenu)))
    versions = [m.version for m in migrations]
    doublons = sorted({v for v in versions if versions.count(v) > 1})
    if doublons:
        raise ErreurMigration(f"Numéro de migration en double : {', '.join(doublons)}")
    return migrations


def _afficher_avertissement(diag: psycopg.errors.Diagnostic) -> None:
    """Avertissements (`RAISE WARNING`) écrits par nos propres migrations, par exemple « pg_cron absent : purge à planifier »
    (story 5.10) : affichés sur la sortie d'erreur ; les autres messages du serveur (notices, informations) sont ignorés."""
    if diag.severity_nonlocalized == "WARNING" and diag.message_primary:
        print(f"Avertissement : {diag.message_primary}", file=sys.stderr)


def appliquer_migrations(
    dsn: str, dossier: Path = DOSSIER_PAR_DEFAUT, delai_verrou: float = DELAI_VERROU_DEFAUT
) -> list[str]:
    """Applique les migrations en attente et renvoie les noms des fichiers appliqués.

    `delai_verrou` borne l'attente du verrou consultatif (secondes).
    """
    migrations = lister_migrations(dossier)
    appliquees: list[str] = []
    with psycopg.connect(dsn, autocommit=True, connect_timeout=10) as connexion:
        connexion.add_notice_handler(_afficher_avertissement)
        # Verrou de session : la seconde exécution attend ici, puis ne trouve plus rien à faire.
        connexion.execute(
            "SELECT set_config('lock_timeout', %s, false)", (f"{int(delai_verrou * 1000)}ms",)
        )
        try:
            connexion.execute("SELECT pg_advisory_lock(%s)", (CLE_VERROU,))
        except psycopg.errors.LockNotAvailable:
            raise ErreurMigration(
                f"Verrou des migrations non obtenu en {delai_verrou:g} s : "
                "une autre exécution est en cours"
            ) from None
        connexion.execute("SELECT set_config('lock_timeout', '0', false)")
        try:
            connexion.execute(CREATION_TABLE)
            connexion.execute(SECURISATION_TABLE)
            deja = {
                ligne[0]: (ligne[1], ligne[2])
                for ligne in connexion.execute("SELECT version, nom, somme FROM schema_migrations")
            }
            par_version = {m.version: m for m in migrations}

            # Tout est vérifié avant d'appliquer quoi que ce soit.
            for version, (nom, somme) in sorted(deja.items()):
                actuelle = par_version.get(version)
                if actuelle is None:
                    raise ErreurMigration(f"Migration appliquée mais fichier absent : {nom}")
                if actuelle.somme != somme:
                    raise ErreurMigration(
                        f"Migration déjà appliquée puis modifiée (somme de contrôle différente) : {nom}"
                    )
            en_attente = [m for m in migrations if m.version not in deja]
            if deja and en_attente and en_attente[0].version < max(deja):
                raise ErreurMigration(
                    f"Migration non appliquée antérieure à une migration appliquée : {en_attente[0].nom}"
                )

            for migration in en_attente:
                with connexion.transaction():
                    connexion.execute(migration.sql)
                    connexion.execute(
                        "INSERT INTO schema_migrations (version, nom, somme) VALUES (%s, %s, %s)",
                        (migration.version, migration.nom, migration.somme),
                    )
                appliquees.append(migration.nom)
        finally:
            try:
                connexion.execute("SELECT pg_advisory_unlock(%s)", (CLE_VERROU,))
            except psycopg.Error:
                pass  # ne jamais masquer l'erreur d'origine ; la fermeture libère le verrou
    return appliquees


_MOTIF_IDENTIFIANT = re.compile(r"^[a-z0-9]{8,32}$")
_HOTE_DIRECT = re.compile(r"^db\.([a-z0-9]+)\.supabase\.co$")


def _decouper(dsn: str):
    """Découpe une URL de connexion `postgresql://` ; None pour tout autre format (jamais d'exception portant la valeur)."""
    try:
        morceaux = urlsplit(dsn)
        morceaux.port  # noqa: B018 : lève ValueError si le port est invalide
    except ValueError:
        return None
    if morceaux.scheme not in ("postgresql", "postgres") or not morceaux.hostname:
        return None
    return morceaux


def nom_hote(dsn: str) -> str | None:
    """Nom d'hôte de l'URL de connexion (sans identifiant, mot de passe ni port) ; None si l'URL n'est pas lisible."""
    morceaux = _decouper(dsn)
    return morceaux.hostname if morceaux else None


def identifiant_projet(dsn: str) -> str | None:
    """Identifiant du projet Supabase lu dans l'URL : suffixe du nom d'utilisateur du pooler (`postgres.<projet>`) ou
    hôte de connexion directe (`db.<projet>.supabase.co`) ; None si l'URL n'en porte pas."""
    morceaux = _decouper(dsn)
    if morceaux is None:
        return None
    utilisateur = unquote(morceaux.username or "")
    if "." in utilisateur:
        candidat = utilisateur.rsplit(".", 1)[1].lower()
        if _MOTIF_IDENTIFIANT.match(candidat):
            return candidat
    direct = _HOTE_DIRECT.match((morceaux.hostname or "").lower())
    return direct.group(1) if direct else None


def identifiant_projet_depuis_url_supabase(url: str | None) -> str | None:
    """Identifiant d'une URL d'API (`https://<projet>.supabase.co`)."""
    try:
        hote = (urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return None
    if hote.endswith(".supabase.co") and hote.count(".") == 2 and _MOTIF_IDENTIFIANT.match(hote.split(".")[0]):
        return hote.split(".")[0]
    return None


def _projets_developpement(args_projets: list[str], environ: Mapping[str, str]) -> set[str]:
    brut = list(args_projets) + (environ.get("PROJETS_DEVELOPPEMENT") or "").split(",")
    return {p.strip().lower() for p in brut if p.strip()}


def verifier_garde_production(dsn: str, confirmation: str | None, projets_developpement: set[str]) -> str:
    """Garde de production, avant toute connexion ; renvoie l'identifiant du projet visé ou lève ErreurMigration (message sans valeur secrète)."""
    if nom_hote(dsn) is None:
        raise ErreurMigration("refus : DATABASE_URL_MIGRATIONS doit être une URL postgresql:// lisible en production")
    identifiant = identifiant_projet(dsn)
    if identifiant is None:
        raise ErreurMigration(
            "refus : l'identifiant du projet Supabase n'est pas lisible dans l'URL (chaîne du pooler `postgres.<projet>` "
            "ou hôte `db.<projet>.supabase.co` attendue)"
        )
    if identifiant in projets_developpement:
        raise ErreurMigration("refus : l'URL est celle d'un projet de développement connu")
    if not confirmation:
        raise ErreurMigration(
            f"refus : ENV=production exige --confirmer-production <identifiant-du-projet> (identifiant lu dans l'URL : {identifiant})"
        )
    if confirmation.strip().lower() != identifiant:
        raise ErreurMigration("refus : --confirmer-production ne correspond pas à l'identifiant du projet lu dans l'URL")
    return identifiant


def _construire_parseur() -> argparse.ArgumentParser:
    parseur = argparse.ArgumentParser(prog="python -m app.migrate", description="Applique les migrations en attente (DATABASE_URL_MIGRATIONS)")
    parseur.add_argument(
        "--confirmer-production", metavar="IDENTIFIANT_PROJET", default=None,
        help="obligatoire avec ENV=production : identifiant du projet Supabase, égal à celui lu dans l'URL",
    )
    parseur.add_argument(
        "--projet-developpement", action="append", default=[], metavar="IDENTIFIANT_PROJET",
        help="identifiant d'un projet de développement connu (répétable ; variable PROJETS_DEVELOPPEMENT, séparée par des virgules) : refusé en production",
    )
    return parseur


def main(argv: list[str] | None = None, environ: Mapping[str, str] | None = None) -> int:
    environ = os.environ if environ is None else environ
    args = _construire_parseur().parse_args(argv)
    dsn = environ.get("DATABASE_URL_MIGRATIONS")
    if not dsn:
        print("Variable requise absente ou vide : DATABASE_URL_MIGRATIONS", file=sys.stderr)
        return 1
    if (environ.get("ENV") or "").strip().lower() == "production":
        try:
            identifiant = verifier_garde_production(
                dsn, args.confirmer_production, _projets_developpement(args.projet_developpement, environ)
            )
        except ErreurMigration as exc:
            print(f"Migrations de production {exc}", file=sys.stderr)
            return 1
        print(f"Production : hôte cible {nom_hote(dsn)}, projet {identifiant}")
        if not _projets_developpement(args.projet_developpement, environ):
            print(
                "Avertissement : aucun projet de développement déclaré (--projet-developpement ou PROJETS_DEVELOPPEMENT) : "
                "le refus d'un projet de développement n'a pu être contrôlé",
                file=sys.stderr,
            )
    else:
        production = identifiant_projet_depuis_url_supabase(environ.get("SUPABASE_URL_PRODUCTION"))
        if production and identifiant_projet(dsn) == production:
            print(
                "Migrations refusées : l'URL cible le projet de SUPABASE_URL_PRODUCTION alors que ENV n'est pas production "
                "(utilisez ENV=production et --confirmer-production)",
                file=sys.stderr,
            )
            return 1
        if args.confirmer_production:
            print("Avertissement : --confirmer-production ignoré (ENV n'est pas production)", file=sys.stderr)
    try:
        delai = float(environ.get("DELAI_VERROU_MIGRATIONS") or DELAI_VERROU_DEFAUT)
        appliquees = appliquer_migrations(dsn, delai_verrou=delai)
    except ValueError:
        print("Valeur invalide pour DELAI_VERROU_MIGRATIONS (nombre de secondes)", file=sys.stderr)
        return 1
    except ErreurMigration as exc:
        print(f"Échec des migrations : {exc}", file=sys.stderr)
        return 1
    except psycopg.errors.RaiseException as exc:
        # Message écrit par nos propres migrations (RAISE EXCEPTION) : explicite et sans valeur sensible.
        print(f"Échec des migrations : {exc.diag.message_primary}", file=sys.stderr)
        return 1
    except psycopg.Error as exc:
        # Le message SQL peut citer des valeurs : on n'affiche que la classe et le SQLSTATE.
        print(
            f"Échec des migrations : erreur Postgres ({type(exc).__name__}, SQLSTATE {exc.sqlstate})",
            file=sys.stderr,
        )
        return 1
    if appliquees:
        for nom in appliquees:
            print(f"Appliquée : {nom}")
    else:
        print("Aucune migration à appliquer.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
