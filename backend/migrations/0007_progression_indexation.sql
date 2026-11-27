-- 0007 : progression de l'indexation et compteur de reprises (story 2.4a).
-- Propriétaire du module : `documents` (seul service d'écriture de `indexation`). Aucune autre table.

-- `pages_total` : nul tant que le PDF n'est pas lu. `pages_traitees` : pages dont le texte a été découpé et
-- vectorisé (remis à zéro à chaque prise en charge). `reprises` : reprises consécutives sur battement périmé
-- (plafond de la story 2.3) ; remis à 0 par une relance manuelle et par une fin en `termine`. `tentative`,
-- elle, ne diminue jamais : une tentative zombie ne doit jamais pouvoir réécrire sous un numéro réutilisé.
ALTER TABLE indexation ADD COLUMN pages_total int;
ALTER TABLE indexation ADD COLUMN pages_traitees int NOT NULL DEFAULT 0;
ALTER TABLE indexation ADD COLUMN reprises int NOT NULL DEFAULT 0;

ALTER TABLE indexation ADD CONSTRAINT indexation_pages_traitees_positive CHECK (pages_traitees >= 0);
ALTER TABLE indexation ADD CONSTRAINT indexation_pages_traitees_bornee
    CHECK (pages_total IS NULL OR pages_traitees <= pages_total);
ALTER TABLE indexation ADD CONSTRAINT indexation_reprises_positive CHECK (reprises >= 0);

-- Droits du rôle applicatif, colonne par colonne (voir 0006) : les nouvelles colonnes doivent être accordées.
GRANT UPDATE (pages_total, pages_traitees, reprises) ON indexation TO ragsco_app;
