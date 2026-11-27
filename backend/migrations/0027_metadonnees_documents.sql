-- 0027 : métadonnées générées d'un Document (couverture par le cours, 2026-11-24). Non appliquée au Supabase réel par la session de
-- développement : le porteur l'applique avec `python -m app.migrate`.
--
-- À la fin d'une indexation réussie, UN appel du petit modèle produit un titre descriptif, un résumé et des mots-clés (le nom de fichier
-- saisi par l'administrateur n'est pas fiable). Colonnes NULLABLES : nulles tant que rien n'est généré (Document non indexé, échec ou
-- sortie non conforme) ; recalculées à chaque réindexation. Le titre généré (sinon le nom du fichier) est lu par la classification des
-- questions ; ni le résumé ni les mots-clés ne servent encore à la recherche, au découpage ou à l'interface d'administration.
-- Seul écrivain : le module `documents` (repository), d'où le seul droit `UPDATE` de ces trois colonnes pour le rôle applicatif.
--
-- Ordre de déploiement : appliquer 0027 AVANT de déployer le code qui la lit (`lister_titres_documents` lit `titre_genere` : sans
-- la colonne, la lecture des titres échoue et la classification se fait sans titres ; l'écriture des métadonnées échoue et reste à nul).
-- Retour arrière manuel (aucune autre table ne dépend de ces colonnes), après avoir redéployé le code précédent :
--   REVOKE UPDATE (titre_genere, resume_genere, mots_cles) ON documents FROM ragsco_app;
--   ALTER TABLE documents DROP COLUMN titre_genere, DROP COLUMN resume_genere, DROP COLUMN mots_cles;
--   DELETE FROM schema_migrations WHERE version = '0027';

ALTER TABLE documents
    ADD COLUMN titre_genere  text CONSTRAINT documents_titre_genere_longueur CHECK (char_length(titre_genere) BETWEEN 1 AND 120),
    ADD COLUMN resume_genere text CONSTRAINT documents_resume_genere_longueur CHECK (char_length(resume_genere) BETWEEN 1 AND 400),
    ADD COLUMN mots_cles     text[] CONSTRAINT documents_mots_cles_nombre CHECK (cardinality(mots_cles) BETWEEN 1 AND 10)
                                    CONSTRAINT documents_mots_cles_sans_nul CHECK (mots_cles IS NULL OR array_position(mots_cles, NULL) IS NULL);

GRANT UPDATE (titre_genere, resume_genere, mots_cles) ON documents TO ragsco_app;
