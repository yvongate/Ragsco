-- 0015 : actions sur une réponse, régénérer et évaluer (story 3.12, volet backend).
-- Numérotation : l'epic prévoyait `0014` ; `0014` est déjà prise par le complément web (story 3.11), cette migration
-- prend donc le numéro libre suivant. Propriétaire du module : `sessions` (seul écrivain de `messages`). Aucune autre table.
--
-- 1. `messages.remplace_message_id` : la réponse régénérée pointe la réponse qu'elle remplace (`ON DELETE SET NULL`).
-- 2. `messages.masquee` : une réponse remplacée est masquée (jamais supprimée, ses Sources restent en base) ; `GET …/messages`
--    ne la renvoie plus.
-- 3. `messages.evaluation` : `positive` ou `negative` (nulle par défaut), écrite sur une réponse finalisée non masquée.
-- 4. CHECK : `remplace_message_id`, `evaluation` et `masquee` ne concernent que les réponses (`assistant`) ; une réponse
--    `en_generation` n'est ni évaluée ni masquée ; une réponse ne se remplace pas elle-même.
-- 5. Trigger de transitions remplacé (0011, 0012 et 0014 le gouvernaient) : en plus de la finalisation d'une réponse
--    (`en_generation` -> statut final), il autorise seulement (a) l'écriture de `evaluation` sur une réponse finalisée non
--    masquée, (b) le passage `masquee = true` d'une réponse finalisée quand une réponse qui la remplace (même question,
--    postérieure, liée par `remplace_message_id`) est finalisée `ok`, `retiree` ou `interrompue` (visible dans la même
--    transaction : la finalisation précède le masquage) et (c) la mise à NULL de `remplace_message_id` par l'action
--    `ON DELETE SET NULL`. Toute autre modification est refusée.

ALTER TABLE messages
    ADD COLUMN remplace_message_id uuid REFERENCES messages (id) ON DELETE SET NULL,
    ADD COLUMN masquee boolean NOT NULL DEFAULT false,
    ADD COLUMN evaluation text CONSTRAINT messages_evaluation_valide
        CHECK (evaluation IS NULL OR evaluation IN ('positive', 'negative'));

ALTER TABLE messages
    ADD CONSTRAINT messages_remplace_selon_role CHECK (remplace_message_id IS NULL OR role = 'assistant'),
    ADD CONSTRAINT messages_remplace_pas_soi_meme CHECK (remplace_message_id IS DISTINCT FROM id),
    ADD CONSTRAINT messages_evaluation_selon_role CHECK (evaluation IS NULL OR role = 'assistant'),
    ADD CONSTRAINT messages_evaluation_selon_statut CHECK (evaluation IS NULL OR statut <> 'en_generation'),
    ADD CONSTRAINT messages_masquee_selon_role CHECK (NOT masquee OR (role = 'assistant' AND statut <> 'en_generation'));

CREATE INDEX messages_remplace_idx ON messages (remplace_message_id) WHERE remplace_message_id IS NOT NULL;

CREATE OR REPLACE FUNCTION messages_controle_maj() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
    -- Mise à NULL du lien par `ON DELETE SET NULL` (suppression de la réponse remplacée) : seule modification permise.
    IF NEW.remplace_message_id IS DISTINCT FROM OLD.remplace_message_id THEN
        IF NEW.remplace_message_id IS NOT NULL
           OR (to_jsonb(NEW) - 'remplace_message_id') IS DISTINCT FROM (to_jsonb(OLD) - 'remplace_message_id') THEN
            RAISE EXCEPTION 'lien de remplacement immuable' USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN NEW;
    END IF;

    IF OLD.role = 'assistant' AND OLD.statut = 'en_generation' THEN
        -- Finalisation (règles de 0011, 0012 et 0014) : jamais d'évaluation ni de masquage à cette occasion.
        IF NEW.evaluation IS NOT NULL OR NEW.masquee THEN
            RAISE EXCEPTION 'évaluation et masquage réservés aux réponses finalisées' USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF NEW.statut NOT IN ('ok', 'retiree', 'interrompue', 'erreur') THEN
            RAISE EXCEPTION 'transition de statut interdite' USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF NEW.statut NOT IN ('ok', 'retiree')
           AND (NEW.decision IS NOT NULL OR NEW.issue IS NOT NULL OR NEW.web_non_consulte) THEN
            RAISE EXCEPTION 'décision réservée aux réponses finalisées' USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN NEW;
    END IF;

    IF OLD.role = 'assistant' THEN
        -- Réponse finalisée : seules `evaluation` (réponse non masquée) et `masquee` (faux -> vrai) peuvent changer,
        -- jamais ensemble.
        IF (to_jsonb(NEW) - 'evaluation' - 'masquee') IS DISTINCT FROM (to_jsonb(OLD) - 'evaluation' - 'masquee') THEN
            RAISE EXCEPTION 'message non modifiable' USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF NEW.masquee IS DISTINCT FROM OLD.masquee THEN
            IF OLD.masquee OR NOT NEW.masquee OR NEW.evaluation IS DISTINCT FROM OLD.evaluation THEN
                RAISE EXCEPTION 'masquage invalide' USING ERRCODE = 'integrity_constraint_violation';
            END IF;
            -- Une réponse de remplacement (même question, postérieure) doit être finalisée sans erreur.
            IF NOT EXISTS (
                SELECT 1 FROM messages n
                WHERE n.session_id = OLD.session_id AND n.message_utilisateur_id = OLD.message_utilisateur_id
                  AND n.id <> OLD.id AND n.remplace_message_id IS NOT NULL AND n.cree_le > OLD.cree_le
                  AND n.statut IN ('ok', 'retiree', 'interrompue')
            ) THEN
                RAISE EXCEPTION 'masquage sans réponse de remplacement finalisée' USING ERRCODE = 'integrity_constraint_violation';
            END IF;
        ELSIF NEW.evaluation IS DISTINCT FROM OLD.evaluation AND OLD.masquee THEN
            RAISE EXCEPTION 'réponse masquée non évaluable' USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN NEW;
    END IF;

    RAISE EXCEPTION 'message non modifiable' USING ERRCODE = 'integrity_constraint_violation';
END
$f$;

-- Droits colonne par colonne : `masquee` et `evaluation` s'ajoutent aux colonnes modifiables ; `remplace_message_id`
-- s'écrit à l'INSERT seulement (droit INSERT de la table) et n'est jamais modifiable par le rôle applicatif.
GRANT UPDATE (masquee, evaluation) ON messages TO ragsco_app;
