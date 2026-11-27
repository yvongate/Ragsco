-- 0025 : compteurs d'usage anonymes (story 6.1).
-- Numérotation : l'epic prévoyait `0022` ; `0022` à `0024` sont prises, cette migration prend le numéro libre suivant.
-- Non appliquée au Supabase réel par la session de développement (voir deferred-work.md).
-- Propriétaire du module : `admin` (seul écrivain de `compteurs_agreges` et `compteurs_profil`, AR-9), par
-- `admin.service.enregistrer_evenement`. Compteurs APPEND-ONLY (AR-10) : jamais décrémentés, recalculés ni supprimés ;
-- la suppression d'une Session, de l'historique, d'un Document ou d'une Matière n'y touche pas (aucune clé étrangère).
--
-- ANONYMES : aucune colonne vers `profils`, `sessions` ni `messages`, aucun texte dans `compteurs_agreges` ; `type` est une
-- liste fermée, miroir de `app/modules/admin/evenements.py` (un test compare les deux). Jours UTC (AR-10).

CREATE TABLE compteurs_agreges (
    jour_utc    date NOT NULL,
    type        text NOT NULL CONSTRAINT compteurs_agreges_type_valide CHECK (
        type IN ('question', 'question_matiere', 'document_cite', 'erreur', 'session_creee')
    ),
    -- Identifiant sentinelle (UUID nul) quand le type ne porte ni Matière ni Document ; SANS clé étrangère : un compteur
    -- survit à la suppression d'un Document ou d'une Matière.
    matiere_id  uuid NOT NULL,
    document_id uuid NOT NULL,
    n           bigint NOT NULL DEFAULT 0 CONSTRAINT compteurs_agreges_n_positif CHECK (n >= 0),
    PRIMARY KEY (jour_utc, type, matiere_id, document_id),
    -- Cohérence des sentinelles : une Matière seulement pour `question_matiere` et `document_cite`, un Document seulement
    -- pour `document_cite`.
    CONSTRAINT compteurs_agreges_matiere_selon_type CHECK (
        type IN ('question_matiere', 'document_cite') OR matiere_id = '00000000-0000-0000-0000-000000000000'
    ),
    CONSTRAINT compteurs_agreges_document_selon_type CHECK (
        type = 'document_cite' OR document_id = '00000000-0000-0000-0000-000000000000'
    )
);

-- Total à vie de questions par Étudiant (FR-15) : aucune date, donc aucune chronologie par Étudiant. Supprimé avec le compte.
CREATE TABLE compteurs_profil (
    profil_id    uuid PRIMARY KEY REFERENCES profils (id) ON DELETE CASCADE,
    nb_questions bigint NOT NULL DEFAULT 0 CONSTRAINT compteurs_profil_nb_questions_positif CHECK (nb_questions >= 0)
);

-- RLS « tout refuser » pour `anon` et `authenticated` (aucune politique) ; politique réservée au rôle applicatif.
ALTER TABLE compteurs_agreges ENABLE ROW LEVEL SECURITY;
ALTER TABLE compteurs_profil ENABLE ROW LEVEL SECURITY;

-- Droits minimaux du rôle applicatif : SELECT, INSERT, et UPDATE de la seule colonne du compteur ; JAMAIS de DELETE.
GRANT SELECT, INSERT ON compteurs_agreges TO ragsco_app;
GRANT UPDATE (n) ON compteurs_agreges TO ragsco_app;
GRANT SELECT, INSERT ON compteurs_profil TO ragsco_app;
GRANT UPDATE (nb_questions) ON compteurs_profil TO ragsco_app;

CREATE POLICY compteurs_agreges_application ON compteurs_agreges
    FOR ALL TO ragsco_app USING (true) WITH CHECK (true);
CREATE POLICY compteurs_profil_application ON compteurs_profil
    FOR ALL TO ragsco_app USING (true) WITH CHECK (true);

DO $$
DECLARE
    r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON TABLE compteurs_agreges, compteurs_profil FROM %I', r);
        END IF;
    END LOOP;
END
$$;
