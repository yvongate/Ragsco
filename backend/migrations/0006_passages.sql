-- 0006 : passages vectorisés, extension `vector`, suivi de fin d'indexation (story 2.3).
-- Propriétaire du module : `documents` (seul service d'écriture de `passages`, `documents`, `indexation`).

-- Échec explicite si pgvector n'est pas installable sur ce serveur : l'exception annule toute la
-- migration (une transaction par fichier) et l'exécuteur sort avec un code non nul.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'vector') THEN
        RAISE EXCEPTION
            'Extension « vector » (pgvector) indisponible sur ce serveur Postgres : migration 0006 non appliquée';
    END IF;
END
$$;

-- Compatibilité Supabase : l'extension se place dans le schéma `extensions` quand il existe (usage de la
-- plateforme), sinon dans le schéma par défaut. Le schéma réel est lu après coup (pg_extension).
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') THEN
        NULL;  -- déjà installée : on garde son schéma
    ELSIF EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'extensions') THEN
        CREATE EXTENSION vector WITH SCHEMA extensions;
    ELSE
        CREATE EXTENSION vector;
    END IF;
END
$$;

-- Le type `vector` et les classes d'opérateurs doivent être visibles pour la suite de cette migration,
-- quel que soit le schéma de l'extension (SET LOCAL : limité à la transaction de la migration).
DO $$
DECLARE
    schema_vector text;
BEGIN
    SELECT n.nspname INTO schema_vector
    FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace
    WHERE e.extname = 'vector';

    PERFORM set_config('search_path', format('public, %I', schema_vector), true);

    -- Le rôle applicatif lit/écrit des colonnes `vector` : il doit voir le schéma de l'extension.
    IF schema_vector <> 'public' THEN
        EXECUTE format('GRANT USAGE ON SCHEMA %I TO ragsco_app', schema_vector);
    END IF;
END
$$;

ALTER TABLE documents ADD COLUMN nb_pages int;
ALTER TABLE indexation ADD COLUMN fin_le timestamptz;

-- Une seule indexation en cours à la fois, garantie en base (prises concurrentes, deux instances).
CREATE UNIQUE INDEX indexation_une_seule_en_cours ON indexation (statut) WHERE statut = 'en_cours';

CREATE TABLE passages (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id      uuid NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    modalite         text NOT NULL CONSTRAINT passages_modalite_valide CHECK (modalite IN ('texte', 'visuel')),
    page             int NOT NULL CONSTRAINT passages_page_valide CHECK (page >= 1),
    section          text,
    texte            text NOT NULL,
    embedding        vector(1536) NOT NULL,
    modele_embedding text NOT NULL,
    dimension        int NOT NULL,
    tentative        int NOT NULL,
    cree_le          timestamptz NOT NULL DEFAULT now(),
    -- Recherche plein texte française (colonne générée, maintenue par Postgres).
    recherche        tsvector GENERATED ALWAYS AS (to_tsvector('french', texte)) STORED
);

CREATE INDEX passages_embedding_hnsw ON passages USING hnsw (embedding vector_cosine_ops);
CREATE INDEX passages_recherche_gin ON passages USING gin (recherche);
CREATE INDEX passages_document_tentative ON passages (document_id, tentative);

ALTER TABLE passages ENABLE ROW LEVEL SECURITY;

-- Droits minimaux du rôle applicatif. `passages` : lecture, insertion et suppression (nettoyage des autres
-- tentatives ou d'un échec), jamais de modification. `indexation` : mise à jour des seules colonnes de la
-- machine d'états. `documents` : seule `nb_pages` est modifiable ; ce droit de colonne permet aussi le
-- verrou `SELECT … FOR SHARE` (qui exige un droit UPDATE sur au moins une colonne).
GRANT SELECT, INSERT, DELETE ON passages TO ragsco_app;
GRANT UPDATE (statut, tentative, dernier_battement, code_erreur, fin_le) ON indexation TO ragsco_app;
GRANT UPDATE (nb_pages) ON documents TO ragsco_app;

CREATE POLICY passages_application ON passages
    FOR ALL TO ragsco_app USING (true) WITH CHECK (true);

-- Sur Supabase, `anon` et `authenticated` reçoivent des droits par défaut sur les nouvelles tables.
DO $$
DECLARE
    r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON TABLE passages FROM %I', r);
        END IF;
    END LOOP;
END
$$;
