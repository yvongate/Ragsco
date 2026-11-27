"""Story 8.5 : procédure Supabase de production (SQL du rôle de lecture, bloc `pg_cron`), limite du bucket.

Aucun test n'atteint un projet Supabase réel : le SQL de la procédure s'exécute sur la base de test jetable avec de faux schémas `cron` et `storage`.
"""

import re
from pathlib import Path

import httpx
import psycopg
import pytest

from app.storage_init import LIMITE_TAILLE_BUCKET_OCTETS, initialiser_bucket

RACINE_DEPOT = Path(__file__).resolve().parents[2]  # `/` dans le conteneur (montages de docker-compose.yml)
PROCEDURE = RACINE_DEPOT / "docs" / "exploitation" / "supabase-production.md"
README = RACINE_DEPOT / "README.md"
MIGRATION_PURGE = Path(__file__).resolve().parents[1] / "migrations" / "0024_purge_garde_fous.sql"


def blocs_sql(texte: str) -> list[str]:
    return [b.strip("\n") for b in re.findall(r"```sql\n(.*?)```", texte, flags=re.S)]


def bloc_contenant(texte: str, extrait: str) -> str:
    trouves = [b for b in blocs_sql(texte) if extrait in b]
    assert len(trouves) == 1, extrait
    return trouves[0]


# --------------------------------------------------------------------------- procédure : SQL et contenu


@pytest.mark.skipif(not PROCEDURE.exists(), reason="procédure non montée dans ce conteneur")
class TestProcedure:
    texte = PROCEDURE.read_text(encoding="utf-8") if PROCEDURE.exists() else ""

    def test_aucun_secret_ni_adresse_dans_la_procedure(self):
        assert not re.search(r"postgres(ql)?://[^<\s]*:[^<\s@]+@", self.texte.replace("<mot-de-passe>", "").replace("<ce mot de passe>", ""))
        assert not re.search(r"eyJ[A-Za-z0-9_-]{10,}|sk-[A-Za-z0-9]{10,}", self.texte)
        mots_de_passe = re.findall(r"PASSWORD '([^']*)'", self.texte)
        assert mots_de_passe and all(m.startswith("REMPLACER_") for m in mots_de_passe)

    def test_contenu_exige_par_les_criteres(self):
        for extrait in (
            "--confirmer-production", "exploitation_lecture", "pg_read_all_data", "DATABASE_URL_MIGRATIONS", "DATABASE_URL_LECTURE", "`DATABASE_URL`",
            "Session pooler", "25 MB", "supabase-<AAAA-MM-JJ>.md", "python -m app.exploitation base", "python -m app.exploitation stockage",
            "https://<ref>.supabase.co/auth/v1/callback", "/auth/callback", "date prévue d'élargissement", "journal-exploitation.md", "aucune liste blanche", "vector", "unaccent", "pg_cron",
        ):
            assert extrait in self.texte, extrait
        assert "0001" in self.texte and "0026" in self.texte

    def test_bloc_cron_identique_au_readme_et_a_la_migration(self):
        def extraire(texte: str) -> str:
            m = re.search(r"-- DEBUT planification pg_cron.*?-- FIN planification pg_cron", texte, flags=re.S)
            assert m
            return m.group(0).replace("\r\n", "\n")

        procedure = extraire(self.texte)
        assert procedure == extraire(MIGRATION_PURGE.read_text(encoding="utf-8"))
        if README.exists():
            assert procedure == extraire(README.read_text(encoding="utf-8"))

    def test_sql_du_role_de_lecture_s_execute_et_donne_des_droits_de_lecture_seule(self, base_vierge):
        creation = bloc_contenant(self.texte, "CREATE ROLE exploitation_lecture")
        bypass = bloc_contenant(self.texte, "ALTER ROLE exploitation_lecture BYPASSRLS")
        politiques = bloc_contenant(self.texte, "CREATE POLICY exploitation_lecture")
        creation = creation.replace("REMPLACER_PAR_LE_MOT_DE_PASSE_DU_ROLE_DE_LECTURE", "mot-de-passe-de-test")
        with psycopg.connect(base_vierge, autocommit=True) as c:
            c.execute("CREATE SCHEMA cron; CREATE SCHEMA storage;")
            c.execute("CREATE TABLE cron.job (jobid int, jobname text); CREATE TABLE cron.job_run_details (runid int)")
            c.execute("CREATE TABLE storage.buckets (id text); CREATE TABLE storage.objects (id text)")
            c.execute("CREATE TABLE t1 (id int); INSERT INTO t1 VALUES (1); ALTER TABLE t1 ENABLE ROW LEVEL SECURITY")
            c.execute("CREATE TABLE schema_migrations (version text); ALTER TABLE schema_migrations ENABLE ROW LEVEL SECURITY")
            try:
                c.execute(creation)
                role = c.execute("SELECT rolsuper, rolcreatedb, rolcreaterole, rolcanlogin, rolbypassrls FROM pg_roles WHERE rolname = 'exploitation_lecture'").fetchone()
                assert role == (False, False, False, True, False)
                assert c.execute("SELECT 'default_transaction_read_only=on' = ANY(rolconfig) FROM pg_roles WHERE rolname = 'exploitation_lecture'").fetchone()[0]
                assert c.execute("SELECT pg_has_role('exploitation_lecture', 'pg_read_all_data', 'USAGE')").fetchone()[0]
                for table in ("cron.job", "cron.job_run_details", "storage.buckets", "storage.objects", "t1"):
                    assert c.execute("SELECT has_table_privilege('exploitation_lecture', %s, 'SELECT')", (table,)).fetchone()[0], table
                    for droit in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                        assert not c.execute("SELECT has_table_privilege('exploitation_lecture', %s, %s)", (table, droit)).fetchone()[0], (table, droit)
                # Variante par politiques (rejouable) : le rôle lit les lignes protégées par la RLS.
                with c.transaction():
                    c.execute("SET LOCAL ROLE exploitation_lecture")
                    assert c.execute("SELECT count(*) FROM t1").fetchone()[0] == 0  # RLS « tout refuser » sans BYPASSRLS ni politique
                    c.execute("RESET ROLE")
                c.execute(politiques)
                c.execute(politiques)  # idempotente
                with c.transaction():
                    c.execute("SET LOCAL ROLE exploitation_lecture")
                    assert c.execute("SELECT count(*) FROM t1").fetchone()[0] == 1
                    assert c.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == 0
                    c.execute("RESET ROLE")
                # Variante BYPASSRLS.
                c.execute("DROP POLICY exploitation_lecture ON t1")
                c.execute(bypass)
                assert c.execute("SELECT rolbypassrls FROM pg_roles WHERE rolname = 'exploitation_lecture'").fetchone()[0]
            finally:
                c.execute("DROP OWNED BY exploitation_lecture")
                c.execute("DROP ROLE exploitation_lecture")

    def test_sql_du_mot_de_passe_applicatif(self, base_vierge):
        # Le rôle réel `ragsco_app` est partagé par les autres suites : le bloc est exécuté sur un rôle jetable de même forme.
        bloc = bloc_contenant(self.texte, "ALTER ROLE ragsco_app PASSWORD")
        assert bloc.startswith("ALTER ROLE ragsco_app PASSWORD 'REMPLACER_PAR_LE_MOT_DE_PASSE_DU_ROLE_APPLICATIF'")
        bloc = bloc.replace("ragsco_app", "app_essai_8_5").replace("REMPLACER_PAR_LE_MOT_DE_PASSE_DU_ROLE_APPLICATIF", "mot-de-passe-de-test")
        with psycopg.connect(base_vierge, autocommit=True) as c:
            c.execute("CREATE ROLE app_essai_8_5 LOGIN NOSUPERUSER")
            try:
                c.execute(bloc)
                assert c.execute("SELECT rolpassword IS NOT NULL FROM pg_authid WHERE rolname = 'app_essai_8_5'").fetchone()[0]
            finally:
                c.execute("DROP ROLE app_essai_8_5")


# --------------------------------------------------------------------------- bucket : limite de 25 Mo


def test_creation_du_bucket_pose_la_limite_de_25_mo():
    corps = []

    def gestionnaire(request):
        if request.method == "GET":
            return httpx.Response(404, json={"error": "Bucket not found"})
        corps.append(request.read())
        return httpx.Response(200, json={"name": "documents"})

    assert initialiser_bucket("http://s.test", "cle", "documents", httpx.MockTransport(gestionnaire)) == "cree"
    assert LIMITE_TAILLE_BUCKET_OCTETS == 25 * 1024 * 1024
    import json

    envoye = json.loads(corps[0])
    assert envoye["public"] is False and envoye["file_size_limit"] == 26214400
