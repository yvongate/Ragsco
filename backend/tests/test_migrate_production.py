"""Garde de production de l'exécuteur de migrations (story 8.5) : aucune connexion réelle, ENV simulé par un dictionnaire."""

import psycopg
import pytest

from app import migrate
from app.migrate import identifiant_projet, identifiant_projet_depuis_url_supabase, nom_hote

PROJET = "abcdefghijklmnopqrst"
PROJET_DEV = "zyxwvutsrqponmlkjihg"
MOT_DE_PASSE = "mot-de-passe-tres-secret-9f3a"
URL_PROD = f"postgresql://postgres.{PROJET}:{MOT_DE_PASSE}@aws-0-eu-west-3.pooler.supabase.com:5432/postgres"
URL_DEV = f"postgresql://postgres.{PROJET_DEV}:{MOT_DE_PASSE}@aws-0-eu-west-3.pooler.supabase.com:5432/postgres"
URL_DIRECTE = f"postgresql://postgres:{MOT_DE_PASSE}@db.{PROJET}.supabase.co:5432/postgres"


@pytest.fixture
def espion(monkeypatch):
    """Remplace l'application des migrations : consigne les appels et n'ouvre AUCUNE connexion."""
    appels: list[str] = []

    def faux(dsn, *args, **kwargs):
        appels.append(dsn)
        return ["0001_essai.sql"]

    monkeypatch.setattr(migrate, "appliquer_migrations", faux)

    def interdit(*args, **kwargs):
        raise AssertionError("connexion interdite")

    monkeypatch.setattr(psycopg, "connect", interdit)
    return appels


def lancer(capsys, argv, **environ):
    code = migrate.main(argv, environ)
    sortie = capsys.readouterr()
    return code, sortie.out, sortie.err


def test_extraction_hote_et_identifiant():
    assert nom_hote(URL_PROD) == "aws-0-eu-west-3.pooler.supabase.com"
    assert identifiant_projet(URL_PROD) == PROJET
    assert identifiant_projet(URL_DIRECTE) == PROJET
    assert identifiant_projet("postgresql://postgres:x@localhost:5432/postgres") is None
    assert identifiant_projet("host=localhost password=secret") is None
    assert nom_hote("host=localhost password=secret") is None
    assert identifiant_projet_depuis_url_supabase(f"https://{PROJET}.supabase.co/") == PROJET
    assert identifiant_projet_depuis_url_supabase("http://localhost:54321") is None


def test_refus_sans_confirmation(espion, capsys):
    code, sortie, erreur = lancer(capsys, [], ENV="production", DATABASE_URL_MIGRATIONS=URL_PROD)
    assert code == 1 and espion == []
    assert "--confirmer-production" in erreur
    assert MOT_DE_PASSE not in sortie + erreur


def test_refus_si_confirmation_differente(espion, capsys):
    code, sortie, erreur = lancer(
        capsys, ["--confirmer-production", PROJET_DEV], ENV="production", DATABASE_URL_MIGRATIONS=URL_PROD
    )
    assert code == 1 and espion == []
    assert "ne correspond pas" in erreur
    assert MOT_DE_PASSE not in sortie + erreur and PROJET_DEV not in erreur


def test_refus_projet_de_developpement_connu(espion, capsys):
    # Même avec une confirmation exacte : le projet de développement est refusé (argument répétable ou variable).
    code, sortie, erreur = lancer(
        capsys,
        ["--confirmer-production", PROJET_DEV, "--projet-developpement", PROJET_DEV],
        ENV="production", DATABASE_URL_MIGRATIONS=URL_DEV,
    )
    assert code == 1 and espion == []
    assert "développement" in erreur and MOT_DE_PASSE not in sortie + erreur
    code, _, erreur = lancer(
        capsys, ["--confirmer-production", PROJET_DEV],
        ENV="production", DATABASE_URL_MIGRATIONS=URL_DEV, PROJETS_DEVELOPPEMENT=f"autreprojet1, {PROJET_DEV}",
    )
    assert code == 1 and espion == [] and "développement" in erreur


def test_refus_url_sans_identifiant_de_projet(espion, capsys):
    code, _, erreur = lancer(
        capsys, ["--confirmer-production", "postgres"],
        ENV="production", DATABASE_URL_MIGRATIONS=f"postgresql://postgres:{MOT_DE_PASSE}@localhost:5432/postgres",
    )
    assert code == 1 and espion == [] and "identifiant du projet" in erreur and MOT_DE_PASSE not in erreur
    code, _, erreur = lancer(
        capsys, ["--confirmer-production", "x"], ENV="production", DATABASE_URL_MIGRATIONS=f"host=localhost password={MOT_DE_PASSE}"
    )
    assert code == 1 and espion == [] and MOT_DE_PASSE not in erreur


@pytest.mark.parametrize("url", [URL_PROD, URL_DIRECTE])
def test_production_acceptee_affiche_l_hote_sans_mot_de_passe(espion, capsys, url):
    code, sortie, erreur = lancer(
        capsys, ["--confirmer-production", PROJET.upper(), "--projet-developpement", PROJET_DEV],
        ENV="production", DATABASE_URL_MIGRATIONS=url,
    )
    assert code == 0 and espion == [url]
    assert "supabase" in sortie and "Appliquée : 0001_essai.sql" in sortie
    assert MOT_DE_PASSE not in sortie + erreur and "postgres:" not in sortie


def test_production_sans_projet_developpement_declare_avertit(espion, capsys):
    code, _, erreur = lancer(capsys, ["--confirmer-production", PROJET], ENV="production", DATABASE_URL_MIGRATIONS=URL_PROD)
    assert code == 0 and "aucun projet de développement déclaré" in erreur and MOT_DE_PASSE not in erreur


def test_projet_de_production_refuse_sans_env_production(espion, capsys):
    code, sortie, erreur = lancer(
        capsys, [], ENV="local", DATABASE_URL_MIGRATIONS=URL_PROD, SUPABASE_URL_PRODUCTION=f"https://{PROJET}.supabase.co"
    )
    assert code == 1 and espion == [] and "SUPABASE_URL_PRODUCTION" in erreur and MOT_DE_PASSE not in sortie + erreur


def test_developpement_inchange_sans_garde(espion, capsys):
    # Hors production : ni argument ni projet connu exigés, l'URL est transmise telle quelle, aucun hôte affiché.
    code, sortie, erreur = lancer(capsys, [], ENV="local", DATABASE_URL_MIGRATIONS=URL_DEV)
    assert code == 0 and espion == [URL_DEV] and "Production" not in sortie
    code, _, erreur = lancer(capsys, ["--confirmer-production", PROJET], DATABASE_URL_MIGRATIONS=URL_DEV)
    assert code == 0 and "ignoré" in erreur and MOT_DE_PASSE not in erreur


def test_variable_absente_inchangee(espion, capsys):
    code, _, erreur = lancer(capsys, [], ENV="production")
    assert code == 1 and "DATABASE_URL_MIGRATIONS" in erreur and espion == []


def test_developpement_reel_sur_base_de_test(base_vierge, tmp_path, monkeypatch, capsys):
    # Chemin réel (base de test jetable) avec ENV simulé : les migrations s'appliquent comme avant, une seconde exécution n'applique rien.
    (tmp_path / "0001_essai.sql").write_text("CREATE TABLE essai (id int PRIMARY KEY);", encoding="utf-8")
    reel = migrate.appliquer_migrations
    monkeypatch.setattr(migrate, "appliquer_migrations", lambda dsn, delai_verrou=60.0: reel(dsn, tmp_path, delai_verrou))
    environ = {"ENV": "local", "DATABASE_URL_MIGRATIONS": base_vierge}
    assert migrate.main([], environ) == 0
    assert "Appliquée : 0001_essai.sql" in capsys.readouterr().out
    assert migrate.main([], environ) == 0
    assert "Aucune migration" in capsys.readouterr().out


def test_production_refusee_sur_base_de_test_sans_rien_appliquer(base_vierge, tmp_path, monkeypatch, capsys):
    (tmp_path / "0001_essai.sql").write_text("CREATE TABLE essai (id int PRIMARY KEY);", encoding="utf-8")
    reel = migrate.appliquer_migrations
    monkeypatch.setattr(migrate, "appliquer_migrations", lambda dsn, delai_verrou=60.0: reel(dsn, tmp_path, delai_verrou))
    code = migrate.main(["--confirmer-production", "postgres"], {"ENV": "production", "DATABASE_URL_MIGRATIONS": base_vierge})
    assert code == 1
    with psycopg.connect(base_vierge) as c:
        assert c.execute("SELECT to_regclass('schema_migrations') IS NULL").fetchone()[0] is True
    assert "Migrations de production refus" in capsys.readouterr().err
