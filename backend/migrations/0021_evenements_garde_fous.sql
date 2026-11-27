-- 0021 : journal des déclenchements de garde-fous (story 5.1) ; la table `limites_debit` existe depuis la 0001.
-- Numérotation : l'epic prévoyait `0018` ; `0018` à `0020` sont prises, cette migration prend le numéro libre suivant.
-- Non appliquée au Supabase réel par la session de développement (voir deferred-work.md).
-- Propriétaire du module : `guardrails` (seul écrivain de `evenements_garde_fous` et de `limites_debit`, AR-9).
--
-- AUCUNE colonne vers `profils`, `sessions`, `messages`, ni texte libre : un événement ne dit ni qui ni quoi (AR-61, FR-23).
-- `type` et `motif` sont des listes fermées, miroirs de `app/modules/guardrails/evenements.py` (un test compare les deux).

CREATE TABLE evenements_garde_fous (
    id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    type   text NOT NULL CONSTRAINT evenements_garde_fous_type_valide CHECK (
        type IN ('refus_injection', 'refus_contenu', 'pii_detectee', 'reponse_retiree', 'limite_minute', 'limite_ip',
                 'source_ecartee')
    ),
    motif  text CONSTRAINT evenements_garde_fous_motif_valide CHECK (
        motif IS NULL OR motif IN ('sources_insuffisantes', 'verification_indisponible', 'contenu_non_conforme')
    ),
    jour   date NOT NULL DEFAULT (now() AT TIME ZONE 'utc')::date,
    -- Le motif n'existe que pour une Réponse retirée.
    CONSTRAINT evenements_garde_fous_motif_reponse_retiree CHECK (motif IS NULL OR type = 'reponse_retiree')
);

CREATE INDEX evenements_garde_fous_jour_type_idx ON evenements_garde_fous (jour, type);

-- RLS « tout refuser » pour `anon` et `authenticated` (aucune politique) ; politique réservée au rôle applicatif.
ALTER TABLE evenements_garde_fous ENABLE ROW LEVEL SECURITY;

-- Droits minimaux du rôle applicatif : INSERT et SELECT seulement (ni UPDATE ni DELETE : la purge relève de la story 5.10).
GRANT SELECT, INSERT ON evenements_garde_fous TO ragsco_app;

-- Story 5.2 : purge opportuniste des compteurs de débit expirés (`guardrails.repository.purger_expirees`) ; la rétention
-- complète des lignes relève de la story 5.10.
GRANT DELETE ON limites_debit TO ragsco_app;

CREATE POLICY evenements_garde_fous_application ON evenements_garde_fous
    FOR ALL TO ragsco_app USING (true) WITH CHECK (true);

DO $$
DECLARE
    r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON TABLE evenements_garde_fous FROM %I', r);
        END IF;
    END LOOP;
END
$$;
