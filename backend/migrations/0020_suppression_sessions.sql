-- 0020 : suppression d'une Session et de tout l'historique (stories 4.7 et 4.8).
-- Numérotation : l'epic prévoyait `0017` et suivantes ; `0017` à `0019` sont prises, cette migration prend le numéro libre
-- suivant. Aucune table ni colonne. Non appliquée au Supabase réel par la session de développement (voir deferred-work.md).
-- Propriétaire du module : `sessions` (seul écrivain de `sessions`, `messages` et `sources_citees`).
--
-- Seul droit nouveau : `DELETE` sur `sessions` pour le rôle applicatif (`DELETE … WHERE id AND proprietaire_id`, ou
-- `WHERE proprietaire_id` pour tout l'historique). Les messages, les Sources citées et le résumé (colonnes de la ligne)
-- disparaissent par les suppressions en cascade (`messages.session_id`, `messages.message_utilisateur_id`,
-- `sources_citees.message_id`), actions référentielles exécutées avec les droits du propriétaire des tables : AUCUN `DELETE`
-- n'est accordé sur `messages` ni sur `sources_citees` (une suppression directe d'un message reste impossible).
-- La RLS « tout refuser » pour `anon` et `authenticated` est inchangée (la politique du rôle applicatif couvre déjà `DELETE`).

GRANT DELETE ON sessions TO ragsco_app;
