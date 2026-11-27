-- 0009 : modification d'un Document, renommage de Matière et décision sur les passages en quarantaine (story 2.7a).
-- Propriétaire du module : `documents` (seul service d'écriture de `documents`, `matieres` et `passages`).

-- Modification des métadonnées d'un Document : seules ces quatre colonnes deviennent modifiables (en plus de
-- `nb_pages`, `contenu_suspect` et `taille_images_octets`). Jamais `hash_sha256`, `format`, `etat`, `version`
-- ni `nom_fichier_origine`.
GRANT UPDATE (nom, matiere_id, categorie, description) ON documents TO ragsco_app;

-- Renommage d'une Matière : le seul nom change (l'identifiant, référencé par les Documents, est stable).
GRANT UPDATE (nom) ON matieres TO ragsco_app;

-- « Autoriser » un passage en quarantaine : seule la colonne `quarantaine` est modifiable. « Retirer » un
-- passage est une suppression (DELETE déjà accordé par 0006). Ni le texte ni l'embedding ne changent jamais.
GRANT UPDATE (quarantaine) ON passages TO ragsco_app;
