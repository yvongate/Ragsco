-- 0024 : rétention et purge des événements de garde-fous et des compteurs de débit (story 5.10, AR-41, AR-53, AR-59).
-- Numérotation : l'epic prévoyait `0021_purge_garde_fous.sql` ; `0021` à `0023` sont prises (et appliquées) : cette migration
-- prend le numéro libre suivant. Non appliquée au Supabase réel par la session de développement (voir deferred-work.md).
-- Propriétaire du module : `guardrails` (seul écrivain de `evenements_garde_fous` et de `limites_debit`, AR-9).
--
-- 1. `purger_evenements_garde_fous(mois integer DEFAULT 12)` supprime les lignes de `evenements_garde_fous` dont `jour` est
--    antérieur à (aujourd'hui UTC - `mois` mois) : une ligne datée d'exactement 12 mois est conservée, celle de 12 mois plus un
--    jour est supprimée. Elle ne touche aucune autre table, est sûre à relancer et renvoie le nombre de lignes supprimées.
-- 2. `purger_limites_debit(heures integer DEFAULT 2)` supprime les lignes de `limites_debit` dont la fenêtre a débuté il y a plus de
--    `heures` heures. La plus longue fenêtre est d'une heure (création de profil) : une fenêtre en cours (début < 1 h) n'est JAMAIS
--    supprimée, et toute ligne supprimée est terminée depuis plus d'une heure. Même seuil (2 h) que la purge opportuniste de
--    `guardrails.repository.purger_expirees` (story 5.2, une incrémentation sur 200), qui reste en place.
-- 3. Planification `pg_cron` SI l'extension est disponible (bloc DO ci-dessous, rejouable à la main : voir le README du backend) :
--    événements une fois par jour à 03:17 UTC (heure creuse), limites toutes les heures à la minute 07. Idempotente : une tâche de
--    même nom est remplacée. Sans `pg_cron` (extension absente ou droit de la créer refusé) la migration RÉUSSIT, avec l'avertissement
--    « pg_cron absent : purge à planifier » ; les deux fonctions restent utilisables à la main. Les tâches n'appellent aucun modèle ni
--    aucun service externe (AR-59).
--
-- Les fonctions s'exécutent avec les droits de leur propriétaire (SECURITY DEFINER, `search_path` fixé) : le rôle applicatif
-- `ragsco_app` n'a toujours aucun droit DELETE sur `evenements_garde_fous` et ne peut pas les appeler (EXECUTE retiré à PUBLIC).

CREATE FUNCTION purger_evenements_garde_fous(mois integer DEFAULT 12) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $f$
DECLARE
    supprimees bigint;
BEGIN
    IF mois IS NULL OR mois < 1 THEN
        RAISE EXCEPTION 'durée de conservation invalide' USING ERRCODE = 'invalid_parameter_value';
    END IF;
    DELETE FROM evenements_garde_fous
    WHERE jour < (((now() AT TIME ZONE 'utc')::date) - make_interval(months => mois))::date;
    GET DIAGNOSTICS supprimees = ROW_COUNT;
    RETURN supprimees;
END
$f$;

CREATE FUNCTION purger_limites_debit(heures integer DEFAULT 2) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $f$
DECLARE
    supprimees bigint;
BEGIN
    IF heures IS NULL OR heures < 2 THEN  -- jamais sous la plus longue fenêtre (1 h) plus une marge : une fenêtre en cours reste
        RAISE EXCEPTION 'âge de purge invalide' USING ERRCODE = 'invalid_parameter_value';
    END IF;
    DELETE FROM limites_debit WHERE debut < now() - make_interval(hours => heures);
    GET DIAGNOSTICS supprimees = ROW_COUNT;
    RETURN supprimees;
END
$f$;

-- Droits : ni le public ni les rôles de l'API Supabase n'exécutent la purge (le propriétaire et `pg_cron` seuls).
REVOKE ALL ON FUNCTION purger_evenements_garde_fous(integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION purger_limites_debit(integer) FROM PUBLIC;

DO $$
DECLARE
    r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON FUNCTION purger_evenements_garde_fous(integer) FROM %I', r);
            EXECUTE format('REVOKE ALL ON FUNCTION purger_limites_debit(integer) FROM %I', r);
        END IF;
    END LOOP;
END
$$;

-- DEBUT planification pg_cron (copié tel quel dans le README du backend)
DO $$
BEGIN
    -- `pg_cron` est disponible quand `cron.schedule` existe ; sinon on tente de créer l'extension (droit et disponibilité requis).
    IF to_regprocedure('cron.schedule(text,text,text)') IS NULL
       AND EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'pg_cron') THEN
        BEGIN
            CREATE EXTENSION IF NOT EXISTS pg_cron;
        EXCEPTION WHEN OTHERS THEN
            RAISE WARNING 'pg_cron : création de l''extension impossible (SQLSTATE %)', SQLSTATE;
        END;
    END IF;
    IF to_regprocedure('cron.schedule(text,text,text)') IS NULL THEN
        RAISE WARNING 'pg_cron absent : purge à planifier (voir le README du backend)';
    ELSE
        BEGIN
            -- Idempotent : une tâche du même nom est retirée avant d'être replanifiée.
            PERFORM cron.unschedule(jobid) FROM cron.job
                WHERE jobname IN ('purger_evenements_garde_fous', 'purger_limites_debit');
            PERFORM cron.schedule('purger_evenements_garde_fous', '17 3 * * *', 'SELECT public.purger_evenements_garde_fous()');
            PERFORM cron.schedule('purger_limites_debit', '7 * * * *', 'SELECT public.purger_limites_debit()');
        EXCEPTION WHEN OTHERS THEN
            RAISE WARNING 'pg_cron absent : purge à planifier (planification impossible, SQLSTATE %)', SQLSTATE;
        END;
    END IF;
END
$$;
-- FIN planification pg_cron
