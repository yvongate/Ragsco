-- 0023 : drapeau de sujet sensible conservé (story 5.5, AR-12, AR-23).
-- Numérotation : l'epic prévoyait `0019` ; `0019` à `0022` sont déjà prises (et appliquées) : cette migration prend le numéro
-- libre suivant. Propriétaire du module : `sessions` (seul écrivain de `messages`). Aucune autre colonne ni table.
--
-- 1. `messages.sujet_sensible boolean NOT NULL DEFAULT false` : les messages existants valent `false`. Le drapeau est celui de la
--    classification de la question (story 5.1) ; il s'écrit à la seule transition `en_generation` -> `ok`, avec le texte et le
--    statut, dans la même transaction (`finaliser_message_assistant`). Une Réponse `retiree`, `interrompue` ou `erreur` garde
--    `false` (pas de Réponse à qualifier) ; une question (`utilisateur`) aussi.
-- 2. CHECK : le drapeau n'est vrai que pour une Réponse `ok`.
-- 3. Trigger de transitions remplacé (0015 le gouvernait, corps repris à l'identique) : il refuse en plus un drapeau vrai avec un
--    statut final autre que `ok`. Une ligne finalisée reste immuable (le drapeau ne change plus : `to_jsonb(NEW)` est comparé).

ALTER TABLE messages
    ADD COLUMN sujet_sensible boolean NOT NULL DEFAULT false;

ALTER TABLE messages
    ADD CONSTRAINT messages_sujet_sensible_selon_statut CHECK (NOT sujet_sensible OR (role = 'assistant' AND statut = 'ok'));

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
        -- Story 5.5 : le drapeau de sujet sensible ne s'écrit qu'avec une Réponse `ok` (jamais `retiree`, `interrompue`, `erreur`).
        IF NEW.sujet_sensible AND NEW.statut <> 'ok' THEN
            RAISE EXCEPTION 'sujet sensible réservé aux réponses ok' USING ERRCODE = 'integrity_constraint_violation';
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

GRANT UPDATE (sujet_sensible) ON messages TO ragsco_app;
