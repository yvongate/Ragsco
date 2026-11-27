-- 0017 : index de la liste des sessions de la barre latérale (story 4.1).
-- Numérotation : l'epic prévoyait `0015` ; `0015` et `0016` sont prises (stories 3.12 et 3.14), cette migration prend le
-- numéro libre suivant. Aucune nouvelle table ni colonne. Non appliquée au Supabase réel par la session de développement
-- (voir deferred-work.md).

CREATE INDEX sessions_proprietaire_maj_id_idx ON sessions (proprietaire_id, maj_le DESC, id DESC);
