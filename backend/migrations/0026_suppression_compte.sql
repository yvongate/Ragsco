-- 0026 : suppression de compte (story 8.1). Aucune table ni colonne. Non appliquée au Supabase réel par la session de développement :
-- le porteur l'applique avec `python -m app.migrate` (voir A-FAIRE-PAR-YVON.md, section 13).
-- Numérotation : l'epic annonçait « aucune migration » ; le rôle applicatif n'avait aucun droit `DELETE` sur `profils`
-- (0001 : SELECT, INSERT, UPDATE), la suppression de compte en exige un. Cette migration prend le numéro libre suivant.
--
-- Seul droit nouveau : `DELETE` sur `profils` pour le rôle applicatif (`auth.service.supprimer_compte` : `DELETE … WHERE id`, jamais sans
-- filtre, jamais pour l'Administrateur : règle dans le service). Les Sessions, leurs messages et leurs Sources citées (0011, 0013) et la ligne
-- de `compteurs_profil` (0025) disparaissent par les suppressions en cascade, actions référentielles exécutées avec les droits du
-- propriétaire des tables : AUCUN `DELETE` n'est accordé sur `sessions` (déjà accordé en 0020), `messages`, `sources_citees` ni
-- `compteurs_profil`. `compteurs_agreges`, `evenements_garde_fous` et `limites_debit` ne portent aucune clé vers `profils` : intacts.
-- La RLS « tout refuser » pour `anon` et `authenticated` est inchangée (la politique du rôle applicatif couvre déjà `DELETE`).

GRANT DELETE ON profils TO ragsco_app;
