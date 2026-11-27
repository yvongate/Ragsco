import os
import subprocess
import sys
from pathlib import Path

import psycopg
import pytest

from app.migrate import ErreurMigration, appliquer_migrations

BACKEND = Path(__file__).resolve().parent.parent


def ecrire(dossier: Path, nom: str, sql: str) -> None:
    (dossier / nom).write_text(sql, encoding="utf-8")


def compter(dsn: str, requete: str):
    with psycopg.connect(dsn) as c:
        return c.execute(requete).fetchone()[0]


@pytest.fixture
def dossier(tmp_path):
    ecrire(tmp_path, "0001_essai.sql", "CREATE TABLE essai (id int PRIMARY KEY);")
    ecrire(tmp_path, "0002_essai_suite.sql", "ALTER TABLE essai ADD COLUMN nom text;")
    return tmp_path


def test_base_vide_applique_dans_l_ordre(base_vierge, dossier):
    assert appliquer_migrations(base_vierge, dossier) == ["0001_essai.sql", "0002_essai_suite.sql"]
    assert compter(base_vierge, "SELECT count(*) FROM schema_migrations") == 2
    assert compter(base_vierge, "SELECT count(*) FROM information_schema.columns WHERE table_name='essai'") == 2


def test_seconde_execution_n_applique_rien(base_vierge, dossier):
    appliquer_migrations(base_vierge, dossier)
    assert appliquer_migrations(base_vierge, dossier) == []


def test_nouvelle_migration_appliquee_seule(base_vierge, dossier):
    appliquer_migrations(base_vierge, dossier)
    ecrire(dossier, "0003_suite.sql", "CREATE TABLE autre (id int);")
    assert appliquer_migrations(base_vierge, dossier) == ["0003_suite.sql"]


def test_fichier_modifie_echoue_sans_rien_appliquer(base_vierge, dossier):
    appliquer_migrations(base_vierge, dossier)
    ecrire(dossier, "0001_essai.sql", "CREATE TABLE essai (id int PRIMARY KEY); -- modifié")
    ecrire(dossier, "0003_suite.sql", "CREATE TABLE autre (id int);")
    with pytest.raises(ErreurMigration, match="somme de contrôle"):
        appliquer_migrations(base_vierge, dossier)
    assert compter(base_vierge, "SELECT count(*) FROM schema_migrations") == 2
    assert compter(base_vierge, "SELECT to_regclass('autre') IS NULL") is True


def test_fins_de_ligne_crlf_sans_effet_sur_la_somme(dossier):
    from app.migrate import lister_migrations

    cible = dossier / "0002_essai_suite.sql"
    cible.write_bytes(b"ALTER TABLE essai\nADD COLUMN nom text;")
    somme_lf = lister_migrations(dossier)[1].somme
    cible.write_bytes(b"ALTER TABLE essai\r\nADD COLUMN nom text;")
    assert b"\r\n" in cible.read_bytes()
    assert lister_migrations(dossier)[1].somme == somme_lf


def test_fichier_applique_absent_echoue(base_vierge, dossier):
    appliquer_migrations(base_vierge, dossier)
    (dossier / "0002_essai_suite.sql").unlink()
    with pytest.raises(ErreurMigration, match="fichier absent"):
        appliquer_migrations(base_vierge, dossier)


def test_migration_anterieure_non_appliquee_echoue(base_vierge, dossier):
    (dossier / "0001_essai.sql").unlink()
    ecrire(dossier, "0002_essai_suite.sql", "CREATE TABLE essai (id int);")
    appliquer_migrations(base_vierge, dossier)  # applique seulement 0002
    ecrire(dossier, "0001_essai.sql", "SELECT 1;")
    with pytest.raises(ErreurMigration, match="antérieure"):
        appliquer_migrations(base_vierge, dossier)


def test_dossier_absent(base_vierge, tmp_path):
    with pytest.raises(ErreurMigration, match="introuvable"):
        appliquer_migrations(base_vierge, tmp_path / "nexiste_pas")


def test_fichier_non_utf8(base_vierge, dossier):
    (dossier / "0003_latin.sql").write_bytes("-- caf\xe9".encode("latin-1"))
    with pytest.raises(ErreurMigration, match="UTF-8"):
        appliquer_migrations(base_vierge, dossier)


def test_extension_majuscule_refusee(base_vierge, dossier):
    ecrire(dossier, "0003_maj.SQL", "SELECT 1;")
    with pytest.raises(ErreurMigration, match="minuscules"):
        appliquer_migrations(base_vierge, dossier)


def test_attente_du_verrou_bornee(base_vierge, dossier):
    from app.migrate import CLE_VERROU

    with psycopg.connect(base_vierge, autocommit=True) as detenteur:
        detenteur.execute("SELECT pg_advisory_lock(%s)", (CLE_VERROU,))
        with pytest.raises(ErreurMigration, match="Verrou"):
            appliquer_migrations(base_vierge, dossier, delai_verrou=0.5)


def test_erreur_d_origine_non_masquee_par_le_deverrouillage(base_vierge, dossier):
    ecrire(dossier, "0003_cassee.sql", "SELECT pas_une_colonne;")
    with pytest.raises(psycopg.errors.UndefinedColumn):
        appliquer_migrations(base_vierge, dossier)


def test_migration_en_echec_annulee_et_non_enregistree(base_vierge, dossier):
    ecrire(dossier, "0003_cassee.sql", "CREATE TABLE partielle (id int); SELECT pas_une_colonne;")
    with pytest.raises(psycopg.Error):
        appliquer_migrations(base_vierge, dossier)
    # 0001 et 0002 ont leur propre transaction ; 0003 est annulée en entier.
    assert compter(base_vierge, "SELECT count(*) FROM schema_migrations") == 2
    assert compter(base_vierge, "SELECT to_regclass('partielle') IS NULL") is True


def test_numero_en_double_refuse(base_vierge, dossier):
    ecrire(dossier, "0002_autre.sql", "SELECT 1;")
    with pytest.raises(ErreurMigration, match="double"):
        appliquer_migrations(base_vierge, dossier)


def test_executions_simultanees_verrou_consultatif(base_vierge, tmp_path):
    ecrire(tmp_path, "0001_lente.sql", "SELECT pg_sleep(2); CREATE TABLE unique_ici (id int);")
    env = {**os.environ, "DATABASE_URL_MIGRATIONS": base_vierge}
    commande = [sys.executable, "-c", "import sys; from pathlib import Path; "
        "from app.migrate import appliquer_migrations as a; "
        "print(a(sys.argv[1], Path(sys.argv[2])))", base_vierge, str(tmp_path)]  # fmt: skip
    procs = [
        subprocess.Popen(commande, cwd=BACKEND, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for _ in range(2)
    ]
    sorties = [p.communicate(timeout=60) for p in procs]
    assert [p.returncode for p in procs] == [0, 0], sorties
    appliquees = sorted(out.strip() for out, _ in sorties)
    assert appliquees == ["['0001_lente.sql']", "[]"]


def test_commande_cli(base_vierge, dossier):
    env = {**os.environ, "DATABASE_URL_MIGRATIONS": base_vierge}
    sans = {k: v for k, v in env.items() if k != "DATABASE_URL_MIGRATIONS"}
    r = subprocess.run([sys.executable, "-m", "app.migrate"], cwd=BACKEND, env=sans, capture_output=True, text=True)
    assert r.returncode != 0 and "DATABASE_URL_MIGRATIONS" in r.stderr
    r = subprocess.run([sys.executable, "-m", "app.migrate"], cwd=BACKEND, env=env, capture_output=True, text=True)
    assert r.returncode == 0  # dossier réel : 0001 à 0027 appliquées, puis plus rien
    for nom in ("0001_profils.sql", "0002_role_profils.sql", "0003_mode_affichage.sql", "0004_information_vue.sql", "0005_documents.sql", "0006_passages.sql", "0007_progression_indexation.sql", "0008_vision.sql", "0009_decision_passages.sql", "0010_suppression_documents.sql", "0011_sessions_messages.sql", "0012_decision_reponse.sql", "0013_sources_citees.sql", "0014_complement_web.sql", "0015_actions_reponse.sql", "0016_citations_document_supprime.sql", "0017_index_liste_sessions.sql", "0018_resume_session.sql", "0019_recherche_sessions.sql", "0020_suppression_sessions.sql", "0021_evenements_garde_fous.sql", "0022_motif_retrait.sql", "0023_sujet_sensible.sql", "0024_purge_garde_fous.sql", "0025_compteurs.sql", "0026_suppression_compte.sql", "0027_metadonnees_documents.sql"):
        assert nom in r.stdout
    r = subprocess.run([sys.executable, "-m", "app.migrate"], cwd=BACKEND, env=env, capture_output=True, text=True)
    assert r.returncode == 0 and "Aucune migration" in r.stdout


def test_openapi_export(tmp_path):
    import json

    cible = tmp_path / "sortie" / "openapi.json"
    env = {k: v for k, v in os.environ.items() if k not in ("ENV", "DATABASE_URL")}
    r = subprocess.run(
        [sys.executable, "-m", "app.openapi_export", str(cible)],
        cwd=BACKEND, env=env, capture_output=True, text=True,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    schema = json.loads(cible.read_text(encoding="utf-8"))
    assert schema["openapi"].startswith("3.")
    assert "/health" in schema["paths"]
