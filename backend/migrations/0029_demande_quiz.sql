-- 0029 : demande de quiz de l'étudiant (story 9.6). Non appliquée à une base réelle par la session de développement : le porteur
-- l'applique avec `python -m app.migrate`.
--
-- `messages.est_quiz` marque le message de l'étudiant qui demande un quiz. Le quiz en cours d'une Session est la réponse `ok` non
-- masquée au dernier message marqué jusqu'à la question traitée (donc le bon aussi à la régénération). Il disparaît avec ses messages
-- (suppression de la Session, de l'historique ou du compte). Seul écrivain : le module `sessions`, à l'INSERT. Aucun nouveau droit
-- pour le rôle applicatif : les droits `SELECT` et `INSERT` de la table (migration 0011) couvrent la colonne, et aucun `UPDATE` n'est
-- accordé.
--
-- Ordre de déploiement : le code fonctionne sans cette colonne tant que la voie du quiz est inactive (aucune lecture ni écriture).
-- Appliquer 0029 AVANT d'allumer ensemble `TUTEUR_AGENT`, `TUTEUR_COMPLEMENT` et `TUTEUR_EXERCICE` : sans la colonne, l'envoi d'une
-- question échouerait.
-- Retour arrière manuel (aucune autre table ne dépend de cette colonne), après avoir éteint `TUTEUR_AGENT` et redéployé :
--   ALTER TABLE messages DROP COLUMN est_quiz;   -- retire aussi sa contrainte et son index
--   DELETE FROM schema_migrations WHERE version = '0029';

ALTER TABLE messages
    ADD COLUMN est_quiz boolean NOT NULL DEFAULT false
        CONSTRAINT messages_quiz_de_l_etudiant CHECK (NOT est_quiz OR role = 'utilisateur');

-- Lecture du quiz en cours d'une Session, dans l'ordre des messages (`rang`, migration 0018).
CREATE INDEX messages_quiz_idx ON messages (session_id, rang) WHERE est_quiz;
