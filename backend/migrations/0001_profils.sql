-- 0001 : profils des utilisateurs et compteurs de limitation de débit.
-- Propriétaire du module : `auth` (seul service d'écriture de `profils`).

CREATE TABLE profils (
    id                 uuid PRIMARY KEY,          -- identifiant Supabase Auth (claim `sub`)
    email              text NOT NULL,
    nom                text,
    actif              boolean NOT NULL DEFAULT true,
    derniere_connexion timestamptz,
    cree_le            timestamptz NOT NULL DEFAULT now()
);

-- Compteur à fenêtre fixe : `cle` est un condensé salé (jamais une valeur en clair).
CREATE TABLE limites_debit (
    cle   text PRIMARY KEY,
    debut timestamptz NOT NULL DEFAULT now(),
    n     integer NOT NULL
);

-- RLS activée : sans politique, `anon` et `authenticated` n'ont accès à aucune ligne
-- (« tout refuser »). Le propriétaire des tables (rôle des migrations) contourne la RLS.
ALTER TABLE profils ENABLE ROW LEVEL SECURITY;
ALTER TABLE limites_debit ENABLE ROW LEVEL SECURITY;

-- Rôle applicatif : droits minimaux, aucun DDL. Sans mot de passe ici : il se pose hors dépôt
-- (`ALTER ROLE ragsco_app PASSWORD '...'`) puis figure dans DATABASE_URL.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'ragsco_app') THEN
        CREATE ROLE ragsco_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
    END IF;
END
$$;

-- Si le rôle existait déjà, on ramène ses attributs au minimum. Le propriétaire des migrations
-- doit pouvoir créer des rôles (CREATEROLE).
-- L'ALTER n'est exécuté que si un attribut dévie : sur Supabase, le rôle `postgres` n'est pas
-- superutilisateur et se voit refuser tout ALTER ROLE portant sur SUPERUSER/BYPASSRLS, même sans effet.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_roles
        WHERE rolname = 'ragsco_app'
          AND (rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole)
    ) THEN
        ALTER ROLE ragsco_app NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO ragsco_app;
GRANT SELECT, INSERT, UPDATE ON profils TO ragsco_app;
GRANT SELECT, INSERT, UPDATE ON limites_debit TO ragsco_app;

-- Le rôle applicatif n'est pas propriétaire : la RLS s'applique donc à lui. Ces politiques,
-- réservées à ce seul rôle, lui rendent l'accès ; `anon` et `authenticated` n'en ont aucune.
CREATE POLICY profils_application ON profils
    FOR ALL TO ragsco_app USING (true) WITH CHECK (true);
CREATE POLICY limites_debit_application ON limites_debit
    FOR ALL TO ragsco_app USING (true) WITH CHECK (true);

-- Sur Supabase, les rôles `anon` et `authenticated` reçoivent des droits par défaut sur les
-- nouvelles tables : on les retire (défense en profondeur en plus de la RLS). Sur un Postgres
-- ordinaire ces rôles n'existent pas.
DO $$
DECLARE
    r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON TABLE profils, limites_debit FROM %I', r);
        END IF;
    END LOOP;
END
$$;
