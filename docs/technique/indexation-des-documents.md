# Indexation des documents

Référence technique du backend, déplacée du `README.md` racine (stories 2.3 à 2.7a). Texte inchangé. Retour : [README du dépôt](../../README.md), [index de la documentation](../README.md).

## Indexation des documents (story 2.3)

Après le `201` de `POST /api/v1/admin/documents`, une tâche de fond FastAPI indexe le texte natif du PDF :
lecture du fichier dans Storage, extraction page par page (pypdf, sans réseau), découpage en passages de
`PASSAGE_TAILLE_JETONS` jetons avec `PASSAGE_RECOUVREMENT_JETONS` de recouvrement (jamais à cheval sur deux pages),
vectorisation par le port `Embedder` (`text-embedding-3-small`, 1 536 dimensions, par lots, 10 s par appel, un seul
nouvel essai), puis passage de l'indexation à `termine`. Chaque page est aussi lue par la vision (story 2.5a, voir
« Vision et quarantaine » ci-dessous). Comptage de jetons : approximation hors ligne documentée dans `decoupage.py`, pas le tokeniseur du modèle.

- Une seule indexation `en_cours` à la fois (index unique partiel) ; la tâche enchaîne les Documents `en_attente`
  du plus ancien au plus récent. Toute écriture est conditionnée par la tentative courante et `etat = 'actif'`.
- Échecs (`indexation.code_erreur`) : `AUCUN_TEXTE` (aucune page ne produit ni texte natif ni description de la
  vision), `VISION_INDISPONIBLE` (story 2.5a), `FICHIER_ILLISIBLE` (protégé par mot de passe ou
  corrompu), `NOMBRE_PAGES_EXCEDE` (plus de `INDEXATION_PAGES_MAX` pages, avant toute vectorisation),
  `FOURNISSEUR_IA_INDISPONIBLE`, `STOCKAGE_INDISPONIBLE` (Storage indisponible après un seul nouvel essai),
  `INDEXATION_DELAI_DEPASSE`, `ERREUR_INTERNE`. Un fichier absent de Storage donne `FICHIER_ILLISIBLE`. Tous les
  passages du Document (toutes tentatives) sont supprimés dans la transaction qui passe à `echec` ; le fichier
  original n'est jamais supprimé.
- Délai : l'exécution entière est bornée par un délai réel de `INDEXATION_DELAI_BASE_SECONDES` plus
  `INDEXATION_DELAI_PAR_PAGE_SECONDES` (60 s, au lieu des 10 s de la story 2.3 : la vision et les classifications,
  séquentielles, s'ajoutent au texte) par page (recalculé dès que le nombre de pages est connu). Un appel qui ne
  rend jamais la main ne garde donc pas l'unique créneau `en_cours`. Un appel pypdf bloquant dans un fil ne peut pas
  être interrompu : l'attente est abandonnée, le fil finit seul.
- Reprise plafonnée : le plafond (`INDEXATION_TENTATIVES_MAX`, 3) porte sur les REPRISES consécutives sur battement
  périmé (compteur `indexation.reprises`), et non sur `tentative`, qui ne diminue jamais. Les deux premiers battements
  périmés consécutifs repassent le Document `en_attente` (`reprises` + 1) ; au troisième, il passe à `echec` +
  `ERREUR_INTERNE` au lieu d'être relancé sans fin. Une relance manuelle et une fin en `termine` remettent `reprises` à 0.
- Vectorisation page par page : pour inscrire la progression dans la transaction des passages de chaque page, les
  embeddings sont demandés page par page (au moins un appel d'embeddings par page, par lots bornés au sein d'une page) ;
  compromis connu, voir `deferred-work.md`.
- Passages : texte assaini (NUL et substituts Unicode isolés retirés), longueur bornée par
  `PASSAGE_LONGUEUR_MAX_CARACTERES` (6000). Vecteurs NaN ou infinis, ou de forme inattendue :
  `FOURNISSEUR_IA_INDISPONIBLE`. Embeddings : sur 429 ou 5xx, attente de `Retry-After` plafonnée à 2 s avant le seul
  nouvel essai.
- Clé d'API : `OPENAI_API_KEY`. Sans clé, tout Document passe en `FOURNISSEUR_IA_INDISPONIBLE` (aucun appel réseau).
- Journaux : jamais de texte de document, de nom de fichier, de jeton ni de clé.
- Progression (story 2.4a, migration `0007` : `pages_total`, `pages_traitees`, `reprises`) : la prise en charge les
  remet à zéro, la tâche renseigne `pages_total` après lecture du PDF puis incrémente `pages_traitees` après chaque
  page, dans la transaction de ses passages (une page sans texte compte comme traitée). `GET /api/v1/admin/documents`
  et la réponse `201` de l'import portent `progression` (`{pages_total, pages_traitees}` en `en_cours`, sinon `null`)
  et `code_erreur` (code seul, jamais de message technique ; `null` hors `echec`).
- Relance (story 2.4a) : `POST /api/v1/admin/documents/{id}/indexation` (Administrateur ; Étudiant `403 ACCES_REFUSE`)
  fait la transition conditionnelle `echec` ou `termine` (réindexation, story 2.7a) -> `en_attente` (code d'erreur
  effacé, `reprises` à 0, `tentative` jamais diminuée ; depuis `termine`, les passages restent en base jusqu'au
  `termine` de la nouvelle tentative), répond `202` avec le Document puis relance la tâche. Erreurs : `404
  DOCUMENT_INTROUVABLE` (Document inexistant ou non actif) ; `409 INDEXATION_NON_RELANCABLE` (Document `en_cours` ou
  `en_attente` : relance déjà prise en compte, double clic), sans effet.
- Détail, modification et quarantaine (story 2.7a, migration `0009` : `UPDATE` colonne par colonne sur
  `documents(nom, matiere_id, categorie, description)`, `matieres(nom)` et `passages(quarantaine)`, jamais appliquée
  au Supabase réel par la session de développement ; Étudiant `403 ACCES_REFUSE` partout) :
  `GET /api/v1/admin/documents/{id}` (fiche complète, dont `nb_pages`, `fin_le`, `nb_passages_en_quarantaine` ; `404
  DOCUMENT_INTROUVABLE` si inconnu ou en suppression) ; `PATCH /api/v1/admin/documents/{id}` (`nom`, `matiere` par son
  nom, existante ou créée, `categorie`, `description` ; tout autre champ `422 REQUETE_INVALIDE` ; aucun fichier, passage
  ni réindexation, possible pendant une indexation) ; `PATCH /api/v1/admin/matieres/{id}` (`{nom}` ; `409
  MATIERE_EXISTANTE` casse et accents ignorés, `404 MATIERE_INTROUVABLE`) ; `GET /api/v1/admin/matieres` (avec
  `nb_documents`) ; `GET /api/v1/admin/documents/{id}/passages-en-quarantaine` (tentative courante, `nature` `texte` ou
  `visuel`, texte tronqué à 1 000 caractères) ; `POST .../passages/{passage_id}/autoriser` et `DELETE
  .../passages/{passage_id}` (une transaction, recalcul de `contenu_suspect`, réponse `200` avec la fiche à jour ;
  `409 PASSAGE_OBSOLETE`, `404 PASSAGE_INTROUVABLE`).
- Vision et quarantaine (story 2.5a, migration `0008` : `passages.quarantaine`, `documents.contenu_suspect`,
  `documents.taille_images_octets`) : pour CHAQUE page, après le découpage du texte natif, la page est rendue en
  WebP (pypdfium2 + Pillow, `PAGE_IMAGE_GRAND_COTE_PX` = 1 400, `PAGE_IMAGE_QUALITE_WEBP`, une page en mémoire à la
  fois) et déposée dans le bucket privé sous `documents/<id>/pages/<n>` (écrasement, jamais d'URL publique ni signée,
  aucune route ne sert ces images avant l'epic 3) ; le port `LLMClient` (`MODELE_VISION`, 30 s, un nouvel essai, sortie
  JSON `{description}` bornée par `LLM_DESCRIPTION_MAX_CARACTERES`) en tire un passage `visuel` (seul passage d'une
  page scannée : un PDF entièrement scanné devient `termine`). Chaque passage `texte` ou `visuel` est classé avant
  insertion par `MODELE_PETIT` (15 s, un nouvel essai, `{classe: ok | injection}`) : `injection` ou sortie non conforme
  = passage en quarantaine (non interrogeable) et `contenu_suspect` pour le Document, qui peut tout de même passer à
  `termine` ; petit modèle indisponible = `echec` `FOURNISSEUR_IA_INDISPONIBLE` ; vision indisponible ou sortie non
  conforme après le nouvel essai = `echec` `VISION_INDISPONIBLE` (« La lecture des pages par l'analyse d'image est
  indisponible. Relancez l'indexation dans un instant. »). Un échec ne laisse aucun passage. Passages, progression,
  taille des images (cumul de la tentative) et `contenu_suspect` sont écrits dans une seule transaction par page ; à
  `termine`, passages et signalement des autres tentatives sont remplacés (`contenu_suspect` recalculé) et les images
  au-delà du nombre de pages sont supprimées au mieux. Une relance décrit toutes les pages de nouveau (coût accepté).
  Prompts versionnés : `backend/app/prompts/` (`vision_page_v1`, `classification_v1`), le contenu de la page y est une
  donnée délimitée, jamais une instruction. Aucune image ni description n'est envoyée à un traceur. La liste
  `GET /api/v1/admin/documents` expose `contenu_suspect`.
- Migration `0006` : crée l'extension `vector` (pgvector). Sur Supabase, elle se place dans le schéma `extensions` ;
  le rôle applicatif reçoit `USAGE` sur ce schéma. Si l'extension est indisponible, la migration échoue avec un
  message explicite et un code de sortie non nul, sans rien appliquer. La version installée est lue
  (`select extversion from pg_extension where extname = 'vector'`) et journalisée au démarrage.

### Exploitation : veille du plan gratuit de Render

Le plan gratuit de Render met le service en veille après une période d'inactivité, ce qui peut arrêter une
indexation en cours. Aucune donnée n'est perdue : le fichier original reste dans Storage, l'indexation reste
`en_cours` avec un battement qui se périme, et la reprise la relance (dans la limite de
`INDEXATION_TENTATIVES_MAX` prises). Au démarrage du backend puis chaque minute,
le balayage repasse `en_attente` les indexations `en_cours` dont le battement date de plus de 5 minutes (les
Documents dont l'état n'est pas `actif` sont ignorés) et lance les Documents `en_attente` laissés sans tâche ;
la tentative suivante repart de zéro et ses passages remplacent ceux de la précédente à `termine`. Le ping de 7 h à
22 h (AD-40) réveille le service dans cette plage : une indexation interrompue repart dès le réveil. Hors de cette
plage, elle attend le prochain réveil. Deux instances ne traitent jamais le même Document (index unique partiel et
prise conditionnelle). Prévoir jusqu'à 5 minutes avant la reprise après un redémarrage brutal.
