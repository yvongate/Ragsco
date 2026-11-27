-- 0019 : recherche dans les sessions par titre et par contenu (story 4.6).
-- Numérotation : l'epic prévoyait `0017` ; `0017` et `0018` sont prises (stories 4.1 et 4.3), cette migration prend le numéro
-- libre suivant. Aucune table ni colonne. Non appliquée au Supabase réel par la session de développement (voir deferred-work.md).

-- `unaccent()` est seulement STABLE : une expression d'index exige une fonction IMMUABLE. Même enveloppe que `matiere_cle`
-- (migration 0005), sans passage en minuscules (le dictionnaire `french` s'en charge) : schéma et dictionnaire qualifiés.
DO $$
DECLARE
    schema_unaccent text;
BEGIN
    SELECT n.nspname INTO schema_unaccent
    FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace
    WHERE e.extname = 'unaccent';

    EXECUTE format(
        $f$CREATE OR REPLACE FUNCTION unaccent_immuable(texte text) RETURNS text
           LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
           AS $b$ SELECT %1$I.unaccent('%1$I.unaccent'::regdictionary, texte) $b$
        $f$,
        schema_unaccent
    );
END
$$;

-- Droits minimaux : seul le rôle applicatif exécute la fonction (maintenance des index et requêtes) ; rien pour `anon` ni
-- `authenticated` (le rôle de migration, propriétaire, la garde).
REVOKE ALL ON FUNCTION unaccent_immuable(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION unaccent_immuable(text) TO ragsco_app;

-- Sur Supabase, `anon` et `authenticated` reçoivent des droits par défaut sur les nouvelles fonctions : retrait explicite
-- (conditionné à l'existence des rôles, comme la migration 0005).
DO $$
DECLARE
    r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON FUNCTION unaccent_immuable(text) FROM %I', r);
        END IF;
    END LOOP;
END
$$;

CREATE INDEX messages_contenu_fts_idx ON messages
    USING gin (to_tsvector('french', unaccent_immuable(contenu)));

CREATE INDEX sessions_titre_fts_idx ON sessions
    USING gin (to_tsvector('french', unaccent_immuable(coalesce(titre, ''))));
