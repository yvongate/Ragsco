-- 0011 : Sessions et messages (story 3.1).
-- Propriétaire du module : `sessions` (seul service d'écriture de `sessions` et `messages`).
-- Numérotation : `0009` et `0010` existent déjà (epic 2) ; cette migration prend le prochain numéro libre.
-- Aucune autre table : ni `sources_citees`, ni colonne de résumé, ni compteur.

CREATE TABLE sessions (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    proprietaire_id uuid NOT NULL REFERENCES profils (id) ON DELETE CASCADE,
    titre           text,                                   -- posé à la première question (60 caractères)
    cree_le         timestamptz NOT NULL DEFAULT now(),
    maj_le          timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE messages (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id            uuid NOT NULL REFERENCES sessions (id) ON DELETE CASCADE,
    role                  text NOT NULL CONSTRAINT messages_role_valide
                              CHECK (role IN ('utilisateur', 'assistant')),
    contenu               text NOT NULL DEFAULT '',
    statut                text NOT NULL CONSTRAINT messages_statut_valide
                              CHECK (statut IN ('en_generation', 'ok', 'retiree', 'interrompue', 'erreur')),
    client_message_id     uuid,                             -- nul pour un message assistant
    message_utilisateur_id uuid REFERENCES messages (id) ON DELETE CASCADE,  -- assistant -> question
    -- Horodatage réel (et non celui de la transaction) : la question précède toujours sa réponse.
    cree_le               timestamptz NOT NULL DEFAULT clock_timestamp(),
    -- Une question porte son `client_message_id` ; une réponse est liée à sa question et n'a pas d'identifiant client.
    CONSTRAINT messages_liens_selon_role CHECK (
        (role = 'utilisateur' AND client_message_id IS NOT NULL AND message_utilisateur_id IS NULL)
        OR (role = 'assistant' AND client_message_id IS NULL AND message_utilisateur_id IS NOT NULL)
    )
);

-- Un même `client_message_id` n'est enregistré qu'une fois par Session (idempotence de l'envoi).
CREATE UNIQUE INDEX messages_session_client_message_unique
    ON messages (session_id, client_message_id) WHERE client_message_id IS NOT NULL;
CREATE INDEX sessions_proprietaire_maj_idx ON sessions (proprietaire_id, maj_le DESC);
CREATE INDEX messages_session_cree_idx ON messages (session_id, cree_le);

-- Cycle de vie : seule transition d'UPDATE autorisée = réponse `en_generation` -> statut final, avec son texte.
-- Aucune modification d'un message utilisateur, d'une réponse déjà finalisée, ni retour à `en_generation`.
-- (Les stories suivantes, ex. masquage lors d'une régénération, remplaceront cette fonction par une migration.)
CREATE FUNCTION messages_controle_maj() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
    IF OLD.role <> 'assistant' OR OLD.statut <> 'en_generation' THEN
        RAISE EXCEPTION 'message non modifiable' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.statut NOT IN ('ok', 'retiree', 'interrompue', 'erreur') THEN
        RAISE EXCEPTION 'transition de statut interdite' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END
$f$;

CREATE TRIGGER messages_controle_maj BEFORE UPDATE ON messages
    FOR EACH ROW EXECUTE FUNCTION messages_controle_maj();

-- RLS « tout refuser » : sans politique, `anon` et `authenticated` n'ont accès à aucune ligne.
ALTER TABLE sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE messages ENABLE ROW LEVEL SECURITY;

-- Droits minimaux du rôle applicatif, colonne par colonne pour UPDATE : le titre et `maj_le` d'une Session ;
-- le contenu et le statut d'un message (finalisation d'une réponse). Aucun DELETE (epic 4).
GRANT SELECT, INSERT ON sessions TO ragsco_app;
GRANT UPDATE (titre, maj_le) ON sessions TO ragsco_app;
GRANT SELECT, INSERT ON messages TO ragsco_app;
GRANT UPDATE (contenu, statut) ON messages TO ragsco_app;

CREATE POLICY sessions_application ON sessions
    FOR ALL TO ragsco_app USING (true) WITH CHECK (true);
CREATE POLICY messages_application ON messages
    FOR ALL TO ragsco_app USING (true) WITH CHECK (true);

DO $$
DECLARE
    r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON TABLE sessions, messages FROM %I', r);
        END IF;
    END LOOP;
END
$$;
