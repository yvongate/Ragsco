-- 0028 : énoncé apporté par l'étudiant (story 9.4). Non appliquée à une base réelle par la session de développement : le porteur
-- l'applique avec `python -m app.migrate`.
--
-- `messages.est_enonce` marque le message de l'étudiant qui apporte un énoncé. L'énoncé en cours d'une Session est le dernier message
-- marqué jusqu'à la question traitée (donc le bon aussi à la régénération). Il disparaît avec ses messages (suppression de la Session,
-- de l'historique ou du compte). Seul écrivain : le module `sessions`, à l'INSERT. Aucun nouveau droit pour le rôle applicatif :
-- les droits `SELECT` et `INSERT` de la table (migration 0011) couvrent la colonne, et aucun `UPDATE` n'est accordé.
--
-- Ordre de déploiement : le code fonctionne sans cette colonne tant que l'exercice est inactif (aucune lecture ni écriture). Appliquer
-- 0028 AVANT d'allumer `TUTEUR_EXERCICE` (avec `TUTEUR_COMPLEMENT`) : sans la colonne, l'envoi d'une question échouerait.
-- Retour arrière manuel (aucune autre table ne dépend de cette colonne), après avoir éteint `TUTEUR_EXERCICE` et redéployé :
--   ALTER TABLE messages DROP COLUMN est_enonce;   -- retire aussi sa contrainte et son index
--   DELETE FROM schema_migrations WHERE version = '0028';

ALTER TABLE messages
    ADD COLUMN est_enonce boolean NOT NULL DEFAULT false
        CONSTRAINT messages_enonce_de_l_etudiant CHECK (NOT est_enonce OR role = 'utilisateur');

-- Lecture de l'énoncé en cours d'une Session, dans l'ordre des messages (`rang`, migration 0018).
CREATE INDEX messages_enonce_idx ON messages (session_id, rang) WHERE est_enonce;
