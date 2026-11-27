-- 0010 : suppression d'un Document (story 2.8).
-- Propriétaire du module : `documents` (seul service d'écriture de `documents`, `indexation` et `passages`).

-- Transaction 1 : seule la colonne `etat` devient modifiable en plus de celles des migrations précédentes
-- (`actif` -> `suppression_en_cours`). Jamais `hash_sha256`, `format`, `version` ni `nom_fichier_origine`.
GRANT UPDATE (etat) ON documents TO ragsco_app;

-- Transaction 2 puis dernière étape : suppression de la ligne `indexation` (libère le créneau `en_cours`)
-- et de la ligne `documents` (le hash redevient importable). `DELETE` sur `passages` est déjà accordé (0006).
GRANT DELETE ON indexation TO ragsco_app;
GRANT DELETE ON documents TO ragsco_app;
