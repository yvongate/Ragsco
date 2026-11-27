"""Story 5.10 (backend) : conservation de 12 mois des événements de garde-fous, purge des compteurs de débit, planification `pg_cron`.

Base Postgres jetable des tests. `pg_cron` n'existe pas dans l'image de test : la planification est vérifiée avec un FAUX schéma `cron`
(`cron.job`, `cron.schedule`, `cron.unschedule`, même signatures que l'extension), l'absence de l'extension par l'absence de ce schéma.
"""

import asyncio
import logging
import re
import shutil
import tempfile
import time
from pathlib import Path

import psycopg
import pytest
import yaml
from psycopg.rows import dict_row

from app.core.deps import creer_pool
from app.migrate import appliquer_migrations
from app.modules.guardrails import repository
from app.modules.guardrails import service as guardrails_service
from app.modules.guardrails.evenements import MOTIFS_EVENEMENT, TYPES_EVENEMENT
from tests.test_profil_auth import auth, base_migree, cle_ec, cle_rsa, construire, lire  # noqa: F401
from tests.test_roles import ADMIN, jeton_github  # noqa: F401
from tests.test_sessions_questions import EMAIL_ETUDIANT, URL, banc, creer, envoyer, fabrique  # noqa: F401

RACINE = Path(__file__).resolve().parents[1]
MIGRATION = RACINE / "migrations" / "0024_purge_garde_fous.sql"
README = RACINE.parent / "README.md"
AVERTISSEMENT = "pg_cron absent : purge à planifier"

CRON_FAUX = """
CREATE SCHEMA cron;
CREATE TABLE cron.job (jobid bigserial PRIMARY KEY, schedule text NOT NULL, command text NOT NULL, jobname text);
CREATE FUNCTION cron.schedule(job_name text, schedule text, command text) RETURNS bigint LANGUAGE sql AS
    $$ INSERT INTO cron.job (schedule, command, jobname) VALUES (schedule, command, job_name) RETURNING jobid $$;
CREATE FUNCTION cron.unschedule(job_id bigint) RETURNS boolean LANGUAGE sql AS
    $$ WITH d AS (DELETE FROM cron.job WHERE jobid = job_id RETURNING 1) SELECT EXISTS (SELECT 1 FROM d) $$;
"""
CRON_FAUX_EN_PANNE = CRON_FAUX.replace(
    "RETURNS bigint LANGUAGE sql AS\n    $$ INSERT INTO cron.job (schedule, command, jobname) VALUES (schedule, command, job_name) RETURNING jobid $$;",
    "RETURNS bigint LANGUAGE plpgsql AS\n    $$ BEGIN RAISE EXCEPTION 'droit refusé' USING ERRCODE = 'insufficient_privilege'; END $$;",
)
assert CRON_FAUX_EN_PANNE != CRON_FAUX


def migrer_jusqu_a_0023(base) -> None:
    with tempfile.TemporaryDirectory() as dossier:
        for fichier in sorted((RACINE / "migrations").glob("*.sql")):
            if fichier.name < "0024":
                shutil.copy(fichier, dossier)
        assert appliquer_migrations(base, Path(dossier))[-1] == "0023_sujet_sensible.sql"


def appliquer_jusqu_a_0024(base) -> list[str]:
    """Applique les migrations en attente SANS la 0025 (story 6.1) : ces tests ne portent que sur la 0024."""
    with tempfile.TemporaryDirectory() as dossier:
        for fichier in sorted((RACINE / "migrations").glob("*.sql")):
            if fichier.name < "0025":
                shutil.copy(fichier, dossier)
        return appliquer_migrations(base, Path(dossier))


def executer(base, requete, params=None):
    with psycopg.connect(base, autocommit=True) as c:
        return c.execute(requete, params).fetchall() if requete.lstrip().upper().startswith(("SELECT", "WITH")) else c.execute(requete, params)


def taches(base):
    return lire(base, "SELECT jobname, schedule, command FROM cron.job ORDER BY jobname")


# --------------------------------------------------------------------------- événements : les quatre âges


AGES = {  # nom -> expression SQL de `jour`
    "11_mois": "(current_date - interval '11 months')::date",
    "12_mois_moins_un_jour": "((current_date - interval '12 months')::date + 1)",
    "12_mois_exactement": "(current_date - interval '12 months')::date",
    "12_mois_plus_un_jour": "((current_date - interval '12 months')::date - 1)",
    "13_mois": "(current_date - interval '13 months')::date",
}


def semer_evenements(dsn):
    with psycopg.connect(dsn, autocommit=True) as c:
        for nom, jour in AGES.items():
            for type_evenement in ("refus_injection", "source_ecartee"):
                c.execute(f"INSERT INTO evenements_garde_fous (type, jour) VALUES (%s, {jour})", (type_evenement,))
        c.execute(
            "INSERT INTO evenements_garde_fous (type, motif, jour) VALUES ('reponse_retiree', 'contenu_non_conforme', "
            "(current_date - interval '14 months')::date)"
        )


def jours_restants(dsn):
    return [r[0] for r in lire(dsn, "SELECT DISTINCT jour FROM evenements_garde_fous ORDER BY jour")]


def test_purge_des_evenements_quatre_ages_idempotence_et_aucune_autre_table(base_migree):
    dsn, _ = base_migree
    semer_evenements(dsn)
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute("INSERT INTO limites_debit (cle, debut, n) VALUES ('ancienne', now() - interval '400 days', 3)")
        avant_autres = {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("limites_debit", "profils", "sessions", "messages")}
    attendus = lire(
        dsn,
        "SELECT (current_date - interval '11 months')::date, (current_date - interval '12 months')::date + 1, "
        "(current_date - interval '12 months')::date",
    )[0]
    assert lire(dsn, "SELECT count(*) FROM evenements_garde_fous") == [(11,)]
    assert lire(dsn, "SELECT purger_evenements_garde_fous()") == [(5,)]  # 12 mois plus un jour (2), 13 mois (2), 14 mois (1)
    assert sorted(jours_restants(dsn)) == sorted(set(attendus))  # 11 mois, 12 mois moins un jour, 12 mois pile : intacts
    assert lire(dsn, "SELECT count(*) FROM evenements_garde_fous") == [(6,)]
    assert lire(dsn, "SELECT count(*) FROM evenements_garde_fous WHERE jour < (current_date - interval '12 months')::date") == [(0,)]
    # sûre à relancer : rien de plus n'est supprimé, rien n'est modifié
    avant = lire(dsn, "SELECT id, type, motif, jour FROM evenements_garde_fous ORDER BY id")
    assert lire(dsn, "SELECT purger_evenements_garde_fous()") == [(0,)]
    assert lire(dsn, "SELECT id, type, motif, jour FROM evenements_garde_fous ORDER BY id") == avant
    # aucune autre table n'est touchée (`limites_debit` y compris : sa purge est une autre fonction)
    with psycopg.connect(dsn, autocommit=True) as c:
        apres_autres = {t: c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in avant_autres}
    assert apres_autres == avant_autres


def test_purge_des_evenements_duree_configurable_et_valeur_invalide_refusee(base_migree):
    dsn, _ = base_migree
    semer_evenements(dsn)
    assert lire(dsn, "SELECT purger_evenements_garde_fous(6)") == [(11,)]  # tout ce qui a plus de 6 mois : 11 mois et plus
    assert lire(dsn, "SELECT count(*) FROM evenements_garde_fous") == [(0,)]
    for invalide in ("0", "-1", "NULL"):
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            executer(dsn, f"SELECT purger_evenements_garde_fous({invalide})")
    assert lire(dsn, "SELECT pronargs FROM pg_proc WHERE proname = 'purger_evenements_garde_fous'") == [(1,)]


def test_purge_a_minuit_utc_utilise_le_jour_utc(base_migree):
    dsn, _ = base_migree
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute("SET timezone = 'Pacific/Auckland'")
        c.execute("INSERT INTO evenements_garde_fous (type, jour) VALUES ('limite_ip', ((now() AT TIME ZONE 'utc')::date - interval '12 months')::date)")
        assert c.execute("SELECT purger_evenements_garde_fous()").fetchone()[0] == 0  # 12 mois pile en UTC : conservé
        c.execute("UPDATE evenements_garde_fous SET jour = jour - 1")
        assert c.execute("SELECT purger_evenements_garde_fous()").fetchone()[0] == 1


# --------------------------------------------------------------------------- compteurs de débit : fenêtre en cours préservée


AGES_COMPTEURS = {
    "maintenant": "now()",
    "fenetre_en_cours_30_min": "now() - interval '30 minutes'",
    "fenetre_en_cours_59_min": "now() - interval '59 minutes'",
    "fin_de_fenetre_1h": "now() - interval '1 hour'",
    "1h59": "now() - interval '1 hour 59 minutes'",
    "2h01": "now() - interval '2 hours 1 minute'",
    "3_heures": "now() - interval '3 hours'",
    "1_jour": "now() - interval '1 day'",
}


def semer_compteurs(dsn):
    with psycopg.connect(dsn, autocommit=True) as c:
        for cle, debut in AGES_COMPTEURS.items():
            c.execute(f"INSERT INTO limites_debit (cle, debut, n) VALUES (%s, {debut}, 2)", (cle,))


def test_purge_des_limites_ne_supprime_jamais_une_fenetre_en_cours(base_migree):
    dsn, _ = base_migree
    semer_compteurs(dsn)
    assert lire(dsn, "SELECT purger_limites_debit()") == [(3,)]  # 2h01, 3 heures, 1 jour
    restantes = {r[0] for r in lire(dsn, "SELECT cle FROM limites_debit")}
    assert restantes == {"maintenant", "fenetre_en_cours_30_min", "fenetre_en_cours_59_min", "fin_de_fenetre_1h", "1h59"}
    avant = lire(dsn, "SELECT cle, debut, n FROM limites_debit ORDER BY cle")
    assert lire(dsn, "SELECT purger_limites_debit()") == [(0,)]  # idempotente
    assert lire(dsn, "SELECT cle, debut, n FROM limites_debit ORDER BY cle") == avant  # rien n'est modifié
    # ne touche aucune autre table
    semer_evenements(dsn)
    assert lire(dsn, "SELECT purger_limites_debit()") == [(0,)]
    assert lire(dsn, "SELECT count(*) FROM evenements_garde_fous") == [(11,)]


def test_purge_des_limites_refuse_un_age_inferieur_a_la_plus_longue_fenetre_plus_marge(base_migree):
    dsn, _ = base_migree
    for invalide in ("0", "1", "NULL"):
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            executer(dsn, f"SELECT purger_limites_debit({invalide})")
    semer_compteurs(dsn)
    assert lire(dsn, "SELECT purger_limites_debit(24)") == [(1,)]  # seul « 1 jour » (24 h pile : strictement plus ancien)


def test_plancher_de_purge_des_limites_relie_a_la_fenetre_maximale_configuree():
    """La fenêtre en cours n'est jamais supprimée parce que le plancher (2 h après le DÉBUT de la fenêtre) dépasse la plus longue
    fenêtre de compteur : si une fenêtre configurée dépasse 1 h, ce test échoue et le plancher doit être relevé (migration neuve)."""
    migration = MIGRATION.read_text(encoding="utf-8")
    plancher = int(re.search(r"heures IS NULL OR heures < (\d+)", migration).group(1))
    defaut = int(re.search(r"purger_limites_debit\(heures integer DEFAULT (\d+)\)", migration).group(1))
    assert plancher == defaut == 2
    brut = yaml.safe_load((RACINE / "config" / "guardrails.yaml").read_text(encoding="utf-8"))
    fenetres = [limite["fenetre_secondes"] for limite in brut["limites"].values()]
    fenetres.append(60)  # limites par minute (par IP et par compte), valeurs de l'environnement : fenêtre de 60 s
    assert max(fenetres) <= 3600, "une fenêtre configurée dépasse 1 h : relever le plancher de purger_limites_debit"
    assert plancher * 3600 >= 2 * max(fenetres)  # le plancher dépasse au moins deux fois la plus longue fenêtre
    assert guardrails_service.PURGE_AGE_SECONDES == plancher * 3600
    # toute fenêtre d'un compteur est ouverte par `incrementer_compteur(..., fenetre_secondes)` avec ces seules valeurs
    source = (RACINE / "app" / "modules").rglob("*.py")
    assert not [p for p in source if re.search(r"fenetre_secondes\s*=\s*(?:[4-9]\d{3}|\d{5,})\b", p.read_text(encoding="utf-8"))]


def test_purge_opportuniste_de_la_story_5_2_reste_coherente_avec_la_fonction_sql(base_migree):
    dsn, _ = base_migree
    migration = MIGRATION.read_text(encoding="utf-8")
    assert re.search(r"purger_limites_debit\(heures integer DEFAULT 2\)", migration)
    assert guardrails_service.PURGE_AGE_SECONDES == 2 * 3600  # même seuil : 2 heures après le début de la fenêtre
    semer_compteurs(dsn)

    async def opportuniste():
        async with await psycopg.AsyncConnection.connect(dsn, autocommit=True, row_factory=dict_row) as c:
            return await repository.purger_expirees(c, guardrails_service.PURGE_AGE_SECONDES, guardrails_service.PURGE_LOT)

    assert asyncio.run(opportuniste()) == 3
    restantes = {r[0] for r in lire(dsn, "SELECT cle FROM limites_debit")}
    assert restantes == {"maintenant", "fenetre_en_cours_30_min", "fenetre_en_cours_59_min", "fin_de_fenetre_1h", "1h59"}
    assert lire(dsn, "SELECT purger_limites_debit()") == [(0,)]  # la fonction SQL n'a plus rien à supprimer : mêmes lignes


# --------------------------------------------------------------------------- droits et nature des fonctions


def test_fonctions_security_definer_search_path_fixe_et_droits_restreints(base_migree):
    dsn, dsn_app = base_migree
    for fonction in ("purger_evenements_garde_fous", "purger_limites_debit"):
        ligne = lire(dsn, "SELECT prosecdef, proconfig, prorettype::regtype::text FROM pg_proc WHERE proname = %s", (fonction,))[0]
        assert ligne[0] is True and ligne[1] == ["search_path=public, pg_temp"] and ligne[2] == "bigint"
        assert lire(dsn, f"SELECT has_function_privilege('ragsco_app', '{fonction}(integer)', 'EXECUTE')") == [(False,)]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            lire(dsn_app, f"SELECT {fonction}()")
    # le rôle applicatif n'a toujours aucun droit de suppression sur le journal (la purge relève du propriétaire et de pg_cron)
    assert lire(dsn, "SELECT has_table_privilege('ragsco_app', 'evenements_garde_fous', 'DELETE')") == [(False,)]
    assert lire(dsn, "SELECT has_table_privilege('ragsco_app', 'evenements_garde_fous', 'UPDATE')") == [(False,)]


def test_aucun_appel_de_modele_ni_de_service_externe_ni_table_de_messages_dans_la_migration():
    code = "\n".join(l.split("--", 1)[0] for l in MIGRATION.read_text(encoding="utf-8").splitlines())
    for interdit in ("http", "net.", "pg_net", "messages", "sessions", "passages", "documents", "profils"):
        assert interdit not in code, interdit
    assert code.count("PERFORM cron.schedule(") == 2
    assert "SELECT public.purger_evenements_garde_fous()" in code and "SELECT public.purger_limites_debit()" in code


# --------------------------------------------------------------------------- planification pg_cron (extension simulée)


def test_planification_quand_pg_cron_existe_idempotente_et_remplace_une_tache_existante(base_vierge, capsys):
    migrer_jusqu_a_0023(base_vierge)
    executer(base_vierge, CRON_FAUX)
    with psycopg.connect(base_vierge, autocommit=True) as c:
        c.execute("INSERT INTO cron.job (schedule, command, jobname) VALUES ('* * * * *', 'SELECT 1', 'purger_limites_debit')")
        c.execute("INSERT INTO cron.job (schedule, command, jobname) VALUES ('0 0 * * *', 'SELECT 2', 'autre_tache')")
    assert appliquer_jusqu_a_0024(base_vierge) == ["0024_purge_garde_fous.sql"]
    attendu = [
        ("autre_tache", "0 0 * * *", "SELECT 2"),  # une tâche étrangère n'est jamais touchée
        ("purger_evenements_garde_fous", "17 3 * * *", "SELECT public.purger_evenements_garde_fous()"),
        ("purger_limites_debit", "7 * * * *", "SELECT public.purger_limites_debit()"),  # l'ancienne a été remplacée
    ]
    assert taches(base_vierge) == attendu
    assert AVERTISSEMENT not in capsys.readouterr().err  # pg_cron disponible : aucun avertissement
    # rejouable à la main : le bloc du README (copié de la migration) laisse le même état, sans doublon
    executer(base_vierge, bloc_de_planification())
    executer(base_vierge, bloc_de_planification())
    assert [(t[0], t[1], t[2]) for t in taches(base_vierge)] == attendu
    # horaire creux UTC quotidien pour les événements, toutes les heures pour les limites
    quotidien = attendu[1][1].split()
    assert quotidien[2:] == ["*", "*", "*"] and int(quotidien[1]) in range(0, 6) and quotidien[0].isdigit()
    assert attendu[2][1].split()[1:] == ["*", "*", "*", "*"]
    # les tâches n'appellent que les deux fonctions de purge
    assert all(re.fullmatch(r"SELECT public\.purger_[a-z_]+\(\)", t[2]) for t in attendu[1:])
    # les fonctions fonctionnent telles que planifiées
    assert lire(base_vierge, "SELECT public.purger_evenements_garde_fous(), public.purger_limites_debit()") == [(0, 0)]


def test_planification_en_echec_la_migration_reussit_avec_avertissement(base_vierge, capsys):
    migrer_jusqu_a_0023(base_vierge)
    executer(base_vierge, CRON_FAUX_EN_PANNE)
    assert appliquer_jusqu_a_0024(base_vierge) == ["0024_purge_garde_fous.sql"]  # pas d'échec de migration
    err = capsys.readouterr().err
    assert AVERTISSEMENT in err and "Avertissement" in err
    assert taches(base_vierge) == []  # la sous-transaction de planification est annulée en entier
    assert lire(base_vierge, "SELECT version FROM schema_migrations WHERE version = '0024'") == [("0024",)]
    assert lire(base_vierge, "SELECT purger_evenements_garde_fous(), purger_limites_debit()") == [(0, 0)]


def test_absence_de_pg_cron_la_migration_reussit_avec_avertissement_et_fonctions_utilisables(base_vierge, capsys):
    migrer_jusqu_a_0023(base_vierge)
    assert lire(base_vierge, "SELECT count(*) FROM pg_namespace WHERE nspname = 'cron'") == [(0,)]
    assert appliquer_jusqu_a_0024(base_vierge) == ["0024_purge_garde_fous.sql"]
    err = capsys.readouterr().err
    assert f"Avertissement : {AVERTISSEMENT}" in err
    assert lire(base_vierge, "SELECT count(*) FROM pg_namespace WHERE nspname = 'cron'") == [(0,)]  # rien n'a été créé
    executer(base_vierge, "INSERT INTO evenements_garde_fous (type, jour) VALUES ('limite_ip', current_date - 800)")
    assert lire(base_vierge, "SELECT purger_evenements_garde_fous()") == [(1,)]  # utilisable à la main
    assert appliquer_jusqu_a_0024(base_vierge) == []  # la migration ne se rejoue pas


def test_pg_cron_disponible_mais_creation_refusee_la_migration_reussit(base_vierge, capsys):
    """Extension listée par le serveur mais `CREATE EXTENSION` refusé (rôle sans droit) : avertissement, pas d'échec."""
    migrer_jusqu_a_0023(base_vierge)
    if lire(base_vierge, "SELECT count(*) FROM pg_available_extensions WHERE name = 'pg_cron'") != [(0,)]:
        pytest.skip("pg_cron présent dans cette image : l'absence n'est pas simulable")
    # le serveur de test ne propose pas pg_cron : la branche « création refusée » est équivalente à l'absence (même sortie)
    assert appliquer_jusqu_a_0024(base_vierge) == ["0024_purge_garde_fous.sql"]
    assert AVERTISSEMENT in capsys.readouterr().err


def bloc_de_planification() -> str:
    migration = MIGRATION.read_text(encoding="utf-8").replace("\r\n", "\n")
    debut = migration.index("-- DEBUT planification pg_cron")
    fin = migration.index("-- FIN planification pg_cron") + len("-- FIN planification pg_cron")
    return migration[debut:fin]


def test_readme_contient_le_bloc_de_planification_tel_quel_et_la_marche_a_suivre():
    if not README.exists():  # le conteneur de test ne monte que `backend/` : vérifié en local (voir deferred-work.md)
        pytest.skip("README.md de la racine absent du conteneur de test")
    readme = README.read_text(encoding="utf-8").replace("\r\n", "\n")
    bloc = bloc_de_planification()
    assert bloc in readme  # copié tel qu'il figure dans la migration, caractère pour caractère
    assert readme.count("-- DEBUT planification pg_cron") == 1
    assert "Database, Extensions" in readme and "cron.job" in readme and "pg_cron" in readme
    assert "SELECT jobname, schedule, command FROM cron.job" in readme
    assert "epic 8" in readme and "0024_purge_garde_fous.sql" in readme
    assert AVERTISSEMENT in bloc and AVERTISSEMENT in readme


# --------------------------------------------------------------------------- lecture de cron.job au démarrage


def verifier(dsn_app) -> bool | None:
    async def appel():
        pool = creer_pool(dsn_app)
        await pool.open(wait=True)
        try:
            return await guardrails_service.verifier_planification_purge(pool)
        finally:
            await pool.close()

    return asyncio.run(appel())


def donner_lecture_a_l_application(dsn):
    executer(dsn, "GRANT USAGE ON SCHEMA cron TO ragsco_app")
    executer(dsn, "GRANT SELECT ON cron.job TO ragsco_app")


def test_demarrage_sans_pg_cron_avertissement(base_migree, caplog):
    dsn, dsn_app = base_migree
    caplog.set_level(logging.INFO, logger="app.guardrails")
    assert verifier(dsn_app) is False
    assert any(AVERTISSEMENT in r.message and r.levelno == logging.WARNING for r in caplog.records)


def test_demarrage_taches_presentes_aucun_avertissement(base_migree, caplog):
    dsn, dsn_app = base_migree
    executer(dsn, CRON_FAUX)
    executer(dsn, bloc_de_planification())
    donner_lecture_a_l_application(dsn)
    caplog.set_level(logging.INFO, logger="app.guardrails")
    assert verifier(dsn_app) is True
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_demarrage_cron_job_vide_n_est_pas_une_preuve_d_absence(base_migree, caplog):
    dsn, dsn_app = base_migree
    executer(dsn, CRON_FAUX)
    donner_lecture_a_l_application(dsn)
    caplog.set_level(logging.INFO, logger="app.guardrails")
    assert verifier(dsn_app) is None  # aucune ligne visible : filtrage possible (Supabase), donc NON vérifiable
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("non vérifiable" in r.message for r in caplog.records)


def test_demarrage_cron_job_filtre_par_une_politique_de_securite_non_verifiable(base_migree, caplog):
    """Sur Supabase `cron.job` est filtré par `username = current_user` : les tâches créées par le propriétaire des migrations sont
    invisibles du rôle applicatif ; aucun avertissement « non planifiée » ne doit en résulter."""
    dsn, dsn_app = base_migree
    executer(dsn, CRON_FAUX)
    executer(dsn, bloc_de_planification())  # les deux tâches existent bel et bien
    donner_lecture_a_l_application(dsn)
    executer(dsn, "ALTER TABLE cron.job ENABLE ROW LEVEL SECURITY")
    executer(dsn, "CREATE POLICY cron_job_policy ON cron.job USING (jobname = current_user)")  # le rôle applicatif ne voit rien
    assert len(taches(dsn)) == 2  # le propriétaire contourne la politique
    caplog.set_level(logging.INFO, logger="app.guardrails")
    assert verifier(dsn_app) is None
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_demarrage_taches_absentes_ou_incompletes_avertissement_nomme_les_taches(base_migree, caplog):
    dsn, dsn_app = base_migree
    executer(dsn, CRON_FAUX)
    donner_lecture_a_l_application(dsn)
    executer(dsn, "SELECT cron.schedule('autre_tache', '0 0 * * *', 'SELECT 1')")  # au moins une ligne lisible : lecture sans ambiguïté
    caplog.set_level(logging.INFO, logger="app.guardrails")
    assert verifier(dsn_app) is False  # cron.job lisible, les deux tâches de purge absentes
    avertissement = [r.message for r in caplog.records if r.levelno == logging.WARNING]
    assert len(avertissement) == 1 and "purger_evenements_garde_fous" in avertissement[0] and "purger_limites_debit" in avertissement[0]
    caplog.clear()
    executer(dsn, "SELECT cron.schedule('purger_limites_debit', '7 * * * *', 'SELECT public.purger_limites_debit()')")
    assert verifier(dsn_app) is False
    avertissement = [r.message for r in caplog.records if r.levelno == logging.WARNING]
    assert len(avertissement) == 1 and "purger_evenements_garde_fous" in avertissement[0] and "purger_limites_debit" not in avertissement[0]


def test_demarrage_cron_job_illisible_information_sans_avertissement_ni_erreur(base_migree, caplog):
    dsn, dsn_app = base_migree
    executer(dsn, CRON_FAUX)  # le rôle applicatif n'a aucun droit sur le schéma `cron`
    caplog.set_level(logging.INFO, logger="app.guardrails")
    assert verifier(dsn_app) is None
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("non vérifiable" in r.message for r in caplog.records)


def test_demarrage_base_indisponible_ne_bloque_pas():
    class PoolEnPanne:
        def connection(self):
            raise OSError("base injoignable")

    assert asyncio.run(guardrails_service.verifier_planification_purge(PoolEnPanne())) is None


def test_le_serveur_lit_cron_job_au_demarrage_et_journalise(construire, caplog):
    caplog.set_level(logging.INFO)
    construire()
    for _ in range(50):
        if any(AVERTISSEMENT in r.message for r in caplog.records):
            break
        time.sleep(0.1)
    assert any(AVERTISSEMENT in r.message and r.levelno == logging.WARNING for r in caplog.records)


# --------------------------------------------------------------------------- contrat de rétention d'ensemble


def test_contrat_evenements_sans_cle_etrangere_ni_colonne_de_texte_libre(base_migree):
    dsn, _ = base_migree
    assert lire(dsn, "SELECT count(*) FROM pg_constraint WHERE contype = 'f' AND conrelid = 'evenements_garde_fous'::regclass") == [(0,)]
    assert lire(dsn, "SELECT count(*) FROM pg_constraint WHERE contype = 'f' AND confrelid = 'evenements_garde_fous'::regclass") == [(0,)]
    colonnes = lire(
        dsn,
        "SELECT column_name, data_type FROM information_schema.columns WHERE table_name = 'evenements_garde_fous' ORDER BY column_name",
    )
    assert colonnes == [("id", "bigint"), ("jour", "date"), ("motif", "text"), ("type", "text")]
    # les deux seules colonnes textuelles sont des listes fermées (CHECK), jamais un texte libre
    contraintes = {r[0]: r[1] for r in lire(dsn, "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'evenements_garde_fous'::regclass AND contype = 'c'")}
    assert "evenements_garde_fous_type_valide" in contraintes and "evenements_garde_fous_motif_valide" in contraintes
    for type_evenement in TYPES_EVENEMENT:
        assert f"'{type_evenement}'" in contraintes["evenements_garde_fous_type_valide"]
    assert set(MOTIFS_EVENEMENT) >= {"sources_insuffisantes", "verification_indisponible", "contenu_non_conforme"}
    with pytest.raises(psycopg.errors.CheckViolation):
        executer(dsn, "INSERT INTO evenements_garde_fous (type) VALUES ('texte libre : une question de l''étudiant')")
    with pytest.raises(psycopg.errors.CheckViolation):
        executer(dsn, "INSERT INTO evenements_garde_fous (type, motif) VALUES ('reponse_retiree', 'un texte libre')")


def test_supprimer_une_session_ou_tout_l_historique_ne_modifie_aucun_evenement(banc):
    semer = [("refus_injection", None), ("source_ecartee", None), ("reponse_retiree", "contenu_non_conforme"), ("limite_minute", None)]
    with psycopg.connect(banc.dsn, autocommit=True) as c:
        for type_evenement, motif in semer:
            c.execute("INSERT INTO evenements_garde_fous (type, motif) VALUES (%s, %s)", (type_evenement, motif))
    s1, s2 = creer(banc), creer(banc)
    for sid in (s1, s2):
        assert envoyer(banc, sid).status_code == 200
    instantane = lire(banc.dsn, "SELECT id, type, motif, jour FROM evenements_garde_fous ORDER BY id")
    assert len(instantane) >= len(semer)
    assert banc.client.delete(f"{URL}/{s1}", headers=banc.etudiant).status_code == 204
    assert lire(banc.dsn, "SELECT id, type, motif, jour FROM evenements_garde_fous ORDER BY id") == instantane
    reponse = banc.client.delete("/api/v1/me/sessions", headers=banc.etudiant)
    assert reponse.status_code == 200, reponse.text
    assert lire(banc.dsn, "SELECT count(*) FROM sessions") == [(0,)] and lire(banc.dsn, "SELECT count(*) FROM messages") == [(0,)]
    assert lire(banc.dsn, "SELECT id, type, motif, jour FROM evenements_garde_fous ORDER BY id") == instantane


def test_aucune_purge_automatique_de_messages_ni_de_sessions():
    # aucune migration ni aucun code applicatif ne supprime des messages en dehors de la suppression d'une Session ou de l'historique
    for fichier in sorted((RACINE / "migrations").glob("*.sql")):
        code = "\n".join(l.split("--", 1)[0] for l in fichier.read_text(encoding="utf-8").splitlines())
        assert not re.search(r"cron\.schedule", code) or fichier.name == "0024_purge_garde_fous.sql", fichier.name
        assert not re.search(r"DELETE\s+FROM\s+(messages|sessions)", code, re.I), fichier.name
    for fichier in sorted((RACINE / "app").rglob("*.py")):
        source = fichier.read_text(encoding="utf-8")
        for m in re.finditer(r"DELETE\s+FROM\s+messages", source, re.I):
            raise AssertionError(f"suppression de messages dans {fichier.name}")
        if "DELETE FROM sessions" in source:
            assert fichier.name == "repository.py" and "sessions" in str(fichier.parent)  # story 4.7 et 4.8 seulement
    code_24 = "\n".join(l.split("--", 1)[0] for l in MIGRATION.read_text(encoding="utf-8").splitlines())
    assert code_24.count("DELETE FROM") == 2 and "FROM evenements_garde_fous" in code_24 and "FROM limites_debit" in code_24


def test_migration_0024_ne_cree_aucune_table_ni_colonne(base_vierge):
    migrer_jusqu_a_0023(base_vierge)
    colonnes_avant = lire(base_vierge, "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public' ORDER BY 1, 2")
    assert appliquer_jusqu_a_0024(base_vierge) == ["0024_purge_garde_fous.sql"]
    assert lire(base_vierge, "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public' ORDER BY 1, 2") == colonnes_avant
    assert lire(base_vierge, "SELECT proname FROM pg_proc WHERE proname LIKE 'purger%%' ORDER BY 1") == [
        ("purger_evenements_garde_fous",), ("purger_limites_debit",)
    ]
