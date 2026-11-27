-- 0008 : vision sur toutes les pages, quarantaine des passages et signalement des Documents (story 2.5a).
-- Propriétaire du module : `documents` (seul service d'écriture de `documents`, `indexation` et `passages`).

-- `quarantaine` : passage classé `injection` (ou classification non conforme) par la tâche d'indexation ; il
-- n'est pas interrogeable tant que l'administrateur ne l'a pas autorisé (story 2.7). Posée à l'insertion
-- seulement : `passages` n'a toujours aucun droit UPDATE pour le rôle applicatif.
ALTER TABLE passages ADD COLUMN quarantaine boolean NOT NULL DEFAULT false;

-- `contenu_suspect` : au moins un passage de la tentative courante est en quarantaine (recalculé à `termine`).
-- `taille_images_octets` : cumul de la taille des images de pages (WebP) de la tentative en cours ou terminée.
ALTER TABLE documents ADD COLUMN contenu_suspect boolean NOT NULL DEFAULT false;
ALTER TABLE documents ADD COLUMN taille_images_octets bigint NOT NULL DEFAULT 0;
ALTER TABLE documents ADD CONSTRAINT documents_taille_images_positive CHECK (taille_images_octets >= 0);

-- Droits du rôle applicatif, colonne par colonne (voir 0006) : seules ces deux colonnes de `documents` sont
-- modifiables en plus de `nb_pages`. La RLS (« tout refuser » pour `anon` et `authenticated`, politique du seul
-- rôle applicatif) est celle des migrations précédentes ; aucune nouvelle table, donc rien à révoquer.
GRANT UPDATE (contenu_suspect, taille_images_octets) ON documents TO ragsco_app;
