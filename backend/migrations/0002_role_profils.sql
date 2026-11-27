-- 0002 : rôle des profils (Étudiant ou Administrateur).
-- Le rôle est lu dans `profils`, jamais dans le jeton ; aucune route ne permet de le modifier.

-- Les profils existants deviennent tous `etudiant` (valeur par défaut).
ALTER TABLE profils
    ADD COLUMN role text NOT NULL DEFAULT 'etudiant'
    CONSTRAINT profils_role_valide CHECK (role IN ('etudiant', 'administrateur'));

-- Un seul administrateur, y compris sous insertions simultanées.
CREATE UNIQUE INDEX profils_un_seul_administrateur
    ON profils (role) WHERE role = 'administrateur';

-- Le rôle applicatif peut lire et insérer `role` (droit de table existant) mais plus le modifier :
-- l'UPDATE de table est remplacé par un UPDATE colonne par colonne, sans `role` ni `id`.
-- Les migrations qui ajoutent une colonne modifiable doivent l'accorder explicitement.
REVOKE UPDATE ON profils FROM ragsco_app;
GRANT UPDATE (email, nom, actif, derniere_connexion) ON profils TO ragsco_app;
