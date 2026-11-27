-- 0013 : sources citées d'une réponse (story 3.8, volet backend).
-- Numérotation : l'epic prévoyait `0012` ; `0012` est déjà prise par la décision des réponses (story 3.7), cette
-- migration prend donc le numéro libre suivant. Propriétaire du module : `sessions` (seul écrivain de `sources_citees`).
-- Aucune autre table. `ordre` est le numéro `[n]` du prompt de génération (trous conservés) ; l'Extrait n'est JAMAIS
-- copié : seul l'intervalle (`extrait_debut`, `extrait_fin`) dans le texte du passage est stocké (AD-17).
-- `passage_id` et `document_id` passent à NULL quand le passage ou le Document disparaît (suppression d'un Document,
-- story 2.8) : le nom du Document et la page restent figés ici, la story 3.14 affiche « Document supprimé ».

CREATE TABLE sources_citees (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    message_id      uuid NOT NULL REFERENCES messages (id) ON DELETE CASCADE,
    ordre           int NOT NULL CONSTRAINT sources_citees_ordre_valide CHECK (ordre >= 1),
    type            text NOT NULL CONSTRAINT sources_citees_type_valide CHECK (type IN ('cours', 'web', 'visuel')),
    nom_document    text,                                   -- nom figé du Document ; nul pour le web
    page_ou_section text,
    passage_id      uuid REFERENCES passages (id) ON DELETE SET NULL,
    document_id     uuid REFERENCES documents (id) ON DELETE SET NULL,
    extrait_debut   int,
    extrait_fin     int,
    titre           text,                                   -- web (story 3.11)
    url             text,                                   -- web (story 3.11)
    domaine         text,                                   -- web (story 3.11)
    cree_le         timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT sources_citees_message_ordre_unique UNIQUE (message_id, ordre),
    -- Intervalle d'Extrait : absent (les deux nuls) ou 0 <= début < fin ; jamais de texte.
    CONSTRAINT sources_citees_extrait_coherent CHECK (COALESCE(
        (extrait_debut IS NULL AND extrait_fin IS NULL)
        OR (extrait_debut >= 0 AND extrait_fin > extrait_debut),
        false
    ))
);

-- Les suppressions (SET NULL) cherchent par passage ou par Document.
CREATE INDEX sources_citees_passage_idx ON sources_citees (passage_id) WHERE passage_id IS NOT NULL;
CREATE INDEX sources_citees_document_idx ON sources_citees (document_id) WHERE document_id IS NOT NULL;

-- RLS « tout refuser » : sans politique pour `anon` et `authenticated`, aucun accès.
ALTER TABLE sources_citees ENABLE ROW LEVEL SECURITY;

-- Droits minimaux du rôle applicatif : écriture à la finalisation d'une réponse et lecture. Ni UPDATE ni DELETE : une
-- source écrite ne se modifie plus ; la suppression en cascade d'un message et la remise à NULL de `passage_id` /
-- `document_id` sont des actions référentielles exécutées avec les droits du propriétaire de la table (elles ne
-- demandent aucun droit au rôle applicatif, et la suppression d'un Document n'est donc jamais bloquée).
GRANT SELECT, INSERT ON sources_citees TO ragsco_app;

CREATE POLICY sources_citees_application ON sources_citees
    FOR ALL TO ragsco_app USING (true) WITH CHECK (true);

DO $$
DECLARE
    r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON TABLE sources_citees FROM %I', r);
        END IF;
    END LOOP;
END
$$;
