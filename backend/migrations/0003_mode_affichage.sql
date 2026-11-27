-- 0003 : mode d'affichage du profil (clair, sombre ou système), suivi d'un appareil à l'autre.

-- Les profils existants prennent `systeme` (valeur par défaut).
ALTER TABLE profils
    ADD COLUMN mode_affichage text NOT NULL DEFAULT 'systeme'
    CONSTRAINT profils_mode_affichage_valide CHECK (mode_affichage IN ('clair', 'sombre', 'systeme'));

-- L'UPDATE est accordé colonne par colonne depuis 0002 : la nouvelle colonne doit l'être explicitement.
GRANT UPDATE (mode_affichage) ON profils TO ragsco_app;
