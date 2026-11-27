-- 0012 : décision et issue d'une réponse (story 3.7, volet backend).
-- Numérotation : l'epic prévoyait `0011` ; `0011` est déjà prise par les sessions et messages (story 3.1), cette
-- migration prend donc le numéro libre suivant. Propriétaire du module : `sessions` (seul écrivain de `messages`).
-- `decision` : cours | mixte | web ; `issue` : ok | AUCUNE_SOURCE_FIABLE. Nuls pour un message `utilisateur`, pour les
-- messages existants et pour toute réponse qui n'est pas finalisée `ok` (ou `retiree`, epic 5).

ALTER TABLE messages
    ADD COLUMN decision text CONSTRAINT messages_decision_valide
        CHECK (decision IS NULL OR decision IN ('cours', 'mixte', 'web')),
    ADD COLUMN issue text CONSTRAINT messages_issue_valide
        CHECK (issue IS NULL OR issue IN ('ok', 'AUCUNE_SOURCE_FIABLE'));

ALTER TABLE messages
    -- Couples autorisés : aucun (NULL, NULL), (cours, ok), (mixte, ok), (web, AUCUNE_SOURCE_FIABLE).
    ADD CONSTRAINT messages_decision_issue_coherentes CHECK (COALESCE(  -- jamais NULL : un CHECK évalué à NULL passerait
        (decision IS NULL AND issue IS NULL)
        OR (decision IN ('cours', 'mixte') AND issue = 'ok')
        OR (decision = 'web' AND issue = 'AUCUNE_SOURCE_FIABLE'),
        false
    )),
    ADD CONSTRAINT messages_decision_selon_role CHECK (role = 'assistant' OR (decision IS NULL AND issue IS NULL)),
    ADD CONSTRAINT messages_decision_selon_statut CHECK (
        (decision IS NULL AND issue IS NULL) OR statut IN ('ok', 'retiree')
    );

-- Le trigger de 0011 gouverne les transitions d'état d'une réponse (seule transition = `en_generation` -> statut
-- final ; une question ou une réponse finalisée ne se modifie plus). Il est ici remplacé (CREATE OR REPLACE) en
-- gardant ces règles : `decision` et `issue` s'écrivent à cette seule transition, avec le texte et le statut, dans la
-- même transaction (la ligne finalisée devient immuable, `decision` et `issue` comprises). Les droits UPDATE colonne
-- par colonne du rôle applicatif sont étendus à ces deux colonnes (aucun autre droit n'est ajouté).
CREATE OR REPLACE FUNCTION messages_controle_maj() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
    IF OLD.role <> 'assistant' OR OLD.statut <> 'en_generation' THEN
        RAISE EXCEPTION 'message non modifiable' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.statut NOT IN ('ok', 'retiree', 'interrompue', 'erreur') THEN
        RAISE EXCEPTION 'transition de statut interdite' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.statut NOT IN ('ok', 'retiree') AND (NEW.decision IS NOT NULL OR NEW.issue IS NOT NULL) THEN
        RAISE EXCEPTION 'décision réservée aux réponses finalisées' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END
$f$;

GRANT UPDATE (decision, issue) ON messages TO ragsco_app;
