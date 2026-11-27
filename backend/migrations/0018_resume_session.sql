-- 0018 : résumé glissant d'une Session (stories 4.3 et 4.4, volet backend).
-- Numérotation : l'epic prévoyait `0016` ; `0016` et `0017` sont déjà prises (citations d'un Document supprimé, index de la
-- liste des Sessions), cette migration prend donc le numéro libre suivant. Propriétaire du module : `sessions` (seul écrivain
-- de `sessions` et `messages`). Aucune autre table.
--
-- 1. `sessions.resume` : texte du résumé (nul tant qu'aucun résumé n'a été produit ou après une invalidation) ; il vit dans
--    la ligne de la Session et disparaît avec elle (aucune copie ailleurs). Jamais renvoyé par l'API.
-- 2. `sessions.resume_jusqu_au_message_id` : dernier message absorbé par le résumé (la borne `B`) ; `ON DELETE SET NULL`.
-- 3. `sessions.version_resume` : compteur de l'écriture conditionnelle (`UPDATE … WHERE version_resume = :v`), incrémenté par
--    chaque résumé écrit et par chaque invalidation.
-- 4. `messages.rang` : ordre total strict des messages d'une Session (que `cree_le` ne départage pas toujours : la question
--    et la Réponse naissent dans la même transaction). `GENERATED ALWAYS AS IDENTITY` : aucune écriture possible par
--    l'application ; les messages existants reçoivent leur rang dans l'ordre chronologique `(cree_le, question avant réponse, id)`.
--    Le trigger `messages_controle_maj` (0015) n'a pas besoin d'être modifié : une colonne d'identité n'est jamais écrite
--    par un UPDATE de l'application, et les comparaisons `to_jsonb(NEW)` / `to_jsonb(OLD)` voient le même rang.
-- 5. Droits : le rôle applicatif peut mettre à jour ces trois colonnes de `sessions` (colonne par colonne) ; RLS « tout
--    refuser » et autres droits inchangés.

ALTER TABLE sessions
    ADD COLUMN resume text,
    ADD COLUMN resume_jusqu_au_message_id uuid REFERENCES messages (id) ON DELETE SET NULL,
    ADD COLUMN version_resume integer NOT NULL DEFAULT 0 CONSTRAINT sessions_version_resume_positive CHECK (version_resume >= 0);

-- Rang des messages existants : colonne ajoutée sans identité, remplie dans l'ordre chronologique (le trigger de contrôle
-- des modifications est suspendu le temps de ce remplissage, dans cette même transaction), puis transformée en identité qui
-- repart après le plus grand rang attribué.
ALTER TABLE messages ADD COLUMN rang bigint;

ALTER TABLE messages DISABLE TRIGGER messages_controle_maj;
UPDATE messages m SET rang = ordonnes.n
FROM (
    SELECT id, row_number() OVER (ORDER BY cree_le, (role = 'utilisateur') DESC, id) AS n FROM messages
) ordonnes
WHERE m.id = ordonnes.id;
ALTER TABLE messages ENABLE TRIGGER messages_controle_maj;

ALTER TABLE messages ALTER COLUMN rang SET NOT NULL;

DO $f$
DECLARE
    depart bigint;
BEGIN
    SELECT COALESCE(max(rang), 0) + 1 INTO depart FROM messages;
    EXECUTE format('ALTER TABLE messages ALTER COLUMN rang ADD GENERATED ALWAYS AS IDENTITY (START WITH %s)', depart);
END
$f$;

CREATE INDEX messages_session_rang_idx ON messages (session_id, rang);

GRANT UPDATE (resume, resume_jusqu_au_message_id, version_resume) ON sessions TO ragsco_app;
