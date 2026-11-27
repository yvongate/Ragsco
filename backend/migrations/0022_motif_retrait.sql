-- 0022 : motif de retrait d'une Réponse (stories 5.6 et 5.7, volet backend).
-- Numérotation : l'epic prévoyait `0020` ; `0020` à `0021` sont déjà prises (suppression de sessions, événements de
-- garde-fous) et appliquées : cette migration prend le numéro libre suivant. Propriétaire du module : `sessions` (seul
-- écrivain de `messages`). Aucune autre colonne ni table.
--
-- `messages.motif_retrait` : nul, sauf pour un message `retiree` où il vaut `sources_insuffisantes`,
-- `verification_indisponible`, `contenu_non_conforme` ou `reponse_trop_longue` (Réponse plus longue que la limite du contrôle). Il s'écrit à la seule transition `en_generation` -> `retiree`
-- (le trigger de 0014 rend ensuite la ligne immuable). Un message `retiree` plus ancien que cette migration (aucun n'a pu
-- être écrit avant l'epic 5) garderait un motif nul : le CHECK ne l'impose donc pas. Le texte d'une Réponse retirée est
-- VIDÉ à l'écriture (`contenu` = '') ; ses lignes `sources_citees` sont conservées mais jamais renvoyées.

ALTER TABLE messages
    ADD COLUMN motif_retrait text CONSTRAINT messages_motif_retrait_valide CHECK (
        motif_retrait IS NULL
        OR (statut = 'retiree'
            AND motif_retrait IN ('sources_insuffisantes', 'verification_indisponible', 'contenu_non_conforme',
                                  'reponse_trop_longue'))
    );

-- Invariant : le texte d'une Réponse retirée n'est JAMAIS conservé (ni affiché, ni réinjecté).
ALTER TABLE messages
    ADD CONSTRAINT messages_retiree_sans_contenu CHECK (statut <> 'retiree' OR contenu = '') NOT VALID;  -- les lignes existantes (aucune
    -- réponse retirée n'a pu être écrite avant l'epic 5) ne sont pas revérifiées : une ligne finalisée est immuable (trigger)

-- Le journal des garde-fous (0021, déjà appliquée : non modifiée) accepte le nouveau motif.
ALTER TABLE evenements_garde_fous DROP CONSTRAINT evenements_garde_fous_motif_valide;
ALTER TABLE evenements_garde_fous
    ADD CONSTRAINT evenements_garde_fous_motif_valide CHECK (
        motif IS NULL OR motif IN ('sources_insuffisantes', 'verification_indisponible', 'contenu_non_conforme',
                                   'reponse_trop_longue')
    );

GRANT UPDATE (motif_retrait) ON messages TO ragsco_app;
