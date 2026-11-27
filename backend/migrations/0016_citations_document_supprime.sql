-- 0016 : « Document supprimé » dans les sources de l'historique (story 3.14).
-- Numérotation : l'epic ne fixait pas de numéro ; `0016` suit la dernière migration (`0015`). Propriétaire du module :
-- `sessions` (seul écrivain de `sources_citees`). Aucune autre table. Non appliquée au Supabase réel par la session de
-- développement (voir deferred-work.md).
--
-- 1. La suppression d'un Document (story 2.8) purge explicitement ses citations dans la transaction 2 : `passage_id` et
--    `document_id` passent à NULL, la ligne, `ordre`, `nom_document` et `page_ou_section` restent. L'`ON DELETE SET NULL` de
--    0013 ne suffit pas : la ligne `documents` est supprimée EN DERNIER (après la purge Storage), alors qu'une Source doit
--    être « document supprimé » dès la validation de la transaction 2. D'où ce droit UPDATE, limité à ces deux colonnes.
-- 2. Cohérence : le CHECK `sources_citees_coherence_type` (0014) n'impose `passage_id`/`document_id` NULL qu'aux Sources
--    web ; une Source de cours ou de vision peut donc déjà les avoir NULL. Il n'est pas modifié.
-- 3. Trigger d'UPDATE : une citation ne peut que PERDRE ses références. `passage_id` et `document_id` restent inchangés ou
--    passent à NULL (jamais d'autre valeur : aucune réattribution à un Document réimporté). Les actions référentielles
--    (`ON DELETE SET NULL`) respectent cette règle. Les autres colonnes restent protégées par le droit UPDATE limité à
--    ces deux colonnes (le rôle applicatif ne peut rien modifier d'autre).

GRANT UPDATE (passage_id, document_id) ON sources_citees TO ragsco_app;

CREATE FUNCTION sources_citees_controle_maj() RETURNS trigger LANGUAGE plpgsql AS $f$
BEGIN
    IF (NEW.passage_id IS NOT NULL AND NEW.passage_id IS DISTINCT FROM OLD.passage_id)
       OR (NEW.document_id IS NOT NULL AND NEW.document_id IS DISTINCT FROM OLD.document_id) THEN
        RAISE EXCEPTION 'citation sans réattribution' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END
$f$;

CREATE TRIGGER sources_citees_controle_maj BEFORE UPDATE ON sources_citees
    FOR EACH ROW EXECUTE FUNCTION sources_citees_controle_maj();
