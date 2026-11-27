-- 0004 : information de première connexion vue par l'Étudiant (date unique, nulle tant qu'elle n'est pas vue).

ALTER TABLE profils ADD COLUMN information_vue_le timestamptz;

-- L'UPDATE est accordé colonne par colonne depuis 0002 : la nouvelle colonne doit l'être explicitement.
GRANT UPDATE (information_vue_le) ON profils TO ragsco_app;
