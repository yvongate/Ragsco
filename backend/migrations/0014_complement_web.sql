-- 0014 : complément web d'une réponse (story 3.11, volet backend).
-- Numérotation : l'epic prévoyait `0013` ; `0013` est déjà prise par les sources citées (story 3.8), cette migration
-- prend donc le numéro libre suivant. Propriétaire du module : `sessions` (seul écrivain de `messages` et
-- `sources_citees`). Aucune autre table.
--
-- 1. `messages.web_non_consulte` : vrai quand le complément web était nécessaire (décision `mixte` ou `web`) mais n'a pas
--    pu être consulté (délai ou erreur du service de recherche). Écrit à la finalisation, avec le texte, le statut, la
--    décision et l'issue, dans la même transaction.
-- 2. `messages_decision_issue_coherentes` remplacé : la décision `web` avec au moins un résultat web donne maintenant
--    `(web, ok)` ; `(web, AUCUNE_SOURCE_FIABLE)` reste l'aveu (aucun résultat, ou web indisponible).
-- 3. `sources_citees.extrait_web` : extrait court fourni par la recherche web (400 caractères au plus), figé à l'écriture,
--    et `extrait_web_partiel` (vrai quand l'extrait a été COUPÉ par le serveur : fiable, indépendant du texte de l'extrait) ;
--    contraintes de cohérence selon le type (une Source web n'a ni `passage_id` ni `document_id`, une Source de cours ou
--    de vision n'a aucune `url`). `titre`, `url` et `domaine` existent déjà (0013).
-- 4. Trigger d'INSERT sur `sources_citees` : une Source web n'appartient qu'à une réponse de décision `mixte` ou `web`, une
--    Source de cours ou de vision jamais à une réponse de décision `web` (les Sources s'écrivent après la finalisation du
--    message, dans la même transaction : la décision est connue).

ALTER TABLE messages
    ADD COLUMN web_non_consulte boolean NOT NULL DEFAULT false;

ALTER TABLE messages
    DROP CONSTRAINT messages_decision_issue_coherentes;

ALTER TABLE messages
    -- Couples autorisés : aucun (NULL, NULL), (cours, ok), (mixte, ok), (web, ok) [résultats web], (web, AUCUNE_SOURCE_FIABLE).
    ADD CONSTRAINT messages_decision_issue_coherentes CHECK (COALESCE(  -- jamais NULL : un CHECK évalué à NULL passerait
        (decision IS NULL AND issue IS NULL)
        OR (decision IN ('cours', 'mixte', 'web') AND issue = 'ok')
        OR (decision = 'web' AND issue = 'AUCUNE_SOURCE_FIABLE'),
        false
    )),
    -- Une réponse `cours` ne consulte jamais le web ; `web_non_consulte` ne se pose que pour une réponse `mixte` (générée
    -- sur les cours seuls) ou pour l'aveu `web` (aucune source), et seulement pour une réponse `ok` ou `retiree`.
    ADD CONSTRAINT messages_web_non_consulte_coherent CHECK (COALESCE(
        NOT web_non_consulte
        OR (role = 'assistant' AND statut IN ('ok', 'retiree')
            AND ((decision = 'mixte' AND issue = 'ok') OR (decision = 'web' AND issue = 'AUCUNE_SOURCE_FIABLE'))),
        false
    ));

-- Le trigger de 0012 gouverne les transitions d'état d'une réponse. Il est remplacé en gardant ses règles : la décision,
-- l'issue et `web_non_consulte` s'écrivent à la seule transition `en_generation` -> statut final et seulement pour une
-- réponse `ok` ou `retiree` ; la ligne finalisée reste immuable. Droit UPDATE colonne par colonne étendu à la seule
-- colonne `web_non_consulte` (aucun autre droit n'est ajouté).
CREATE OR REPLACE FUNCTION messages_controle_maj() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
    IF OLD.role <> 'assistant' OR OLD.statut <> 'en_generation' THEN
        RAISE EXCEPTION 'message non modifiable' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.statut NOT IN ('ok', 'retiree', 'interrompue', 'erreur') THEN
        RAISE EXCEPTION 'transition de statut interdite' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.statut NOT IN ('ok', 'retiree')
       AND (NEW.decision IS NOT NULL OR NEW.issue IS NOT NULL OR NEW.web_non_consulte) THEN
        RAISE EXCEPTION 'décision réservée aux réponses finalisées' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END
$f$;

GRANT UPDATE (web_non_consulte) ON messages TO ragsco_app;

ALTER TABLE sources_citees
    ADD COLUMN extrait_web text CONSTRAINT sources_citees_extrait_web_court
        CHECK (extrait_web IS NULL OR char_length(extrait_web) <= 400),
    ADD COLUMN extrait_web_partiel boolean NOT NULL DEFAULT false;

ALTER TABLE sources_citees
    -- Source web : titre, URL absolue http(s) et domaine renseignés (valeurs du service de recherche, figées), jamais de
    -- passage ni de Document. Source de cours ou de vision : aucune URL, aucun domaine, aucun extrait web.
    ADD CONSTRAINT sources_citees_coherence_type CHECK (COALESCE(
        (type = 'web'
            AND passage_id IS NULL AND document_id IS NULL
            AND titre IS NOT NULL AND domaine IS NOT NULL
            AND url IS NOT NULL AND url ~* '^https?://[^[:space:]]+$')
        OR (type IN ('cours', 'visuel') AND url IS NULL AND domaine IS NULL AND extrait_web IS NULL
            AND NOT extrait_web_partiel),
        false
    ));

CREATE FUNCTION sources_citees_controle_decision() RETURNS trigger LANGUAGE plpgsql AS $f$
DECLARE
    decision_message text;
BEGIN
    SELECT decision INTO decision_message FROM messages WHERE id = NEW.message_id;
    IF NEW.type = 'web' AND decision_message IS DISTINCT FROM 'mixte' AND decision_message IS DISTINCT FROM 'web' THEN
        RAISE EXCEPTION 'source web réservée à une réponse mixte ou web' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.type IN ('cours', 'visuel') AND decision_message = 'web' THEN
        RAISE EXCEPTION 'source de cours impossible pour une réponse web' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END
$f$;

CREATE TRIGGER sources_citees_controle_decision BEFORE INSERT ON sources_citees
    FOR EACH ROW EXECUTE FUNCTION sources_citees_controle_decision();
