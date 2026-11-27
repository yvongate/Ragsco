-- 0005 : Matières, Documents et état d'indexation (story 2.1).
-- Propriétaire du module : `documents` (seul service d'écriture de ces trois tables).
-- Aucune autre table : ni `passages`, ni extension `vector` (migration 0006).

-- Extension `unaccent`. Choix de compatibilité : aucun schéma imposé. Sur un Postgres ordinaire elle
-- s'installe dans `public` ; sur Supabase elle peut déjà être dans `extensions`. Le schéma réel est lu
-- ci-dessous (pg_extension) pour que la fonction ne dépende pas du `search_path` de l'appelant.
CREATE EXTENSION IF NOT EXISTS unaccent;

-- `unaccent()` est seulement STABLE : une expression d'index exige une fonction IMMUABLE. Cette
-- enveloppe qualifie le schéma et le dictionnaire (résultat figé, donc sûr à déclarer IMMUABLE).
DO $$
DECLARE
    schema_unaccent text;
BEGIN
    SELECT n.nspname INTO schema_unaccent
    FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace
    WHERE e.extname = 'unaccent';

    EXECUTE format(
        $f$CREATE OR REPLACE FUNCTION matiere_cle(texte text) RETURNS text
           LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
           AS $b$ SELECT lower(%1$I.unaccent('%1$I.unaccent'::regdictionary, texte)) $b$
        $f$,
        schema_unaccent
    );

    -- Le rôle applicatif exécute la fonction (maintenance de l'index) : il doit pouvoir lire le schéma
    -- de l'extension quand il n'est pas `public`.
    IF schema_unaccent <> 'public' THEN
        EXECUTE format('GRANT USAGE ON SCHEMA %I TO ragsco_app', schema_unaccent);
    END IF;
END
$$;

CREATE TABLE matieres (
    id      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    nom     text NOT NULL,
    cree_le timestamptz NOT NULL DEFAULT now()
);

-- « Réseaux » et « reseaux » désignent la même Matière (casse et accents ignorés).
CREATE UNIQUE INDEX matieres_nom_unique ON matieres (matiere_cle(nom));

CREATE TABLE documents (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    nom                text NOT NULL,
    nom_fichier_origine text NOT NULL,   -- jamais dans les journaux ni dans Storage
    format             text CONSTRAINT documents_format_valide CHECK (format IN ('pdf')),
    taille_octets      bigint,
    hash_sha256        text NOT NULL CONSTRAINT documents_hash_sha256_unique UNIQUE,
    matiere_id         uuid NOT NULL REFERENCES matieres (id),
    categorie          text NOT NULL CONSTRAINT documents_categorie_valide
                           CHECK (categorie IN ('cours', 'td', 'tp', 'examen', 'ancien_sujet', 'support_complementaire')),
    description        text,
    etat               text NOT NULL DEFAULT 'actif' CONSTRAINT documents_etat_valide
                           CHECK (etat IN ('actif', 'suppression_en_cours')),
    version            int NOT NULL DEFAULT 1,
    importe_le         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE indexation (
    document_id       uuid PRIMARY KEY REFERENCES documents (id) ON DELETE CASCADE,
    statut            text NOT NULL DEFAULT 'en_attente' CONSTRAINT indexation_statut_valide
                          CHECK (statut IN ('en_attente', 'en_cours', 'termine', 'echec')),
    tentative         int NOT NULL DEFAULT 0,
    dernier_battement timestamptz,
    code_erreur       text
);

-- RLS « tout refuser » : sans politique, `anon` et `authenticated` n'ont accès à aucune ligne.
ALTER TABLE matieres ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE indexation ENABLE ROW LEVEL SECURITY;

-- Droits minimaux du rôle applicatif : lecture et insertion seulement, sans DDL. Aucun UPDATE n'est
-- nécessaire à cette story ; les suivantes l'accorderont colonne par colonne.
GRANT SELECT, INSERT ON matieres TO ragsco_app;
GRANT SELECT, INSERT ON documents TO ragsco_app;
GRANT SELECT, INSERT ON indexation TO ragsco_app;

-- Le rôle applicatif n'est pas propriétaire : la RLS s'applique à lui. Politique réservée à ce seul
-- rôle (les droits de table ci-dessus restent la limite réelle).
CREATE POLICY matieres_application ON matieres
    FOR ALL TO ragsco_app USING (true) WITH CHECK (true);
CREATE POLICY documents_application ON documents
    FOR ALL TO ragsco_app USING (true) WITH CHECK (true);
CREATE POLICY indexation_application ON indexation
    FOR ALL TO ragsco_app USING (true) WITH CHECK (true);

-- Sur Supabase, `anon` et `authenticated` reçoivent des droits par défaut sur les nouvelles tables.
DO $$
DECLARE
    r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON TABLE matieres, documents, indexation FROM %I', r);
        END IF;
    END LOOP;
END
$$;
