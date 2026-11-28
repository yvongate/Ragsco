# Sessions, questions et génération des réponses

Référence technique du backend, déplacée du `README.md` racine (stories 3.1 à 3.14, 4.3, 4.4 et 6.1). Texte inchangé. Retour : [README du dépôt](../../README.md), [index de la documentation](../README.md).

## Sessions et questions (story 3.1)

Migration `0011_sessions_messages.sql` (tables `sessions` et `messages`, RLS « tout refuser », droits `ragsco_app` :
`SELECT`/`INSERT`, `UPDATE` colonne par colonne sur `sessions(titre, maj_le)` et `messages(contenu, statut)`, aucun
`DELETE`). Les migrations `0009` et `0010` existant déjà (epic 2), les migrations suivantes de l'epic 3 sont décalées
d'un cran (`0012`…). Jamais appliquée au Supabase réel par la session de développement.

- `POST /api/v1/sessions` (sans corps, Étudiant actif) : `201 {id, titre: null, cree_le}` ; le propriétaire vient du jeton.
  Administrateur : `403 ACCES_REFUSE` ; compte désactivé : `403 COMPTE_DESACTIVE`.
- `POST /api/v1/sessions/{session_id}/messages` `{client_message_id, contenu}` : la question (`ok`) et la réponse
  (`en_generation`) sont créées en UNE transaction (titre de 60 caractères coupé à un mot posé s'il manque, `maj_le`
  mis à jour), puis la réponse est un flux `text/event-stream` (`Cache-Control: no-cache`, `X-Accel-Buffering: no`,
  commentaire `: keep-alive` toutes les `SSE_MAINTIEN_SECONDES` = 10 s, trames `event:` / `data:` JSON). Le port
  `PipelineReponse` (`backend/app/ports/pipeline_reponse.py`) produit les événements (implémentation réelle en story 3.2,
  voir ci-dessous). `fin` finalise le message `ok`, `erreur` ou une panne du pipeline `erreur`, une coupure du client
  `interrompue`.
- Erreurs (codes déjà dans AD-29, aucun ajout) : `404 SESSION_INTROUVABLE` (Session d'autrui, inconnue ou mal formée,
  jamais 403 ni 422), `422 REQUETE_INVALIDE` (vide, espaces, corps invalide), `422 QUESTION_TROP_LONGUE` (plus de 2 000
  caractères après retrait des espaces de bord), `409 REQUETE_INVALIDE` (même `client_message_id` déjà reçu dans la
  Session : aucune ligne créée ; la rejouabilité vient en story 3.13).
- `GET /api/v1/sessions/{session_id}/sources/{source_id}/image` (story 3.10, Étudiant actif) : `200 image/webp` avec
  `Cache-Control: private, max-age=300`, `X-Content-Type-Options: nosniff`, `Content-Disposition: inline`. Seules la
  Session et la Source viennent du chemin : UNE requête filtrée par propriétaire vérifie que la Source appartient à un
  message `ok` de la Session de l'appelant, que `document_id` et une page numérique (`p. 3` ou `p. 3, section`, lue dans
  la ligne) sont renseignés et que le Document est `actif` ; l'image est lue par `documents.service.lire_image_page`
  (port `FileStorage`, `documents/<id>/pages/<n>`, 8 Mio au plus, aucune connexion tenue pendant la lecture). Toute autre
  situation : `404 IMAGE_INTROUVABLE` sans révéler la cause (autre échec du Storage : `503 SERVICE_INDISPONIBLE`) ; exige aussi indexation `termine` et page <= `nb_pages`. Aucune
  route de liste des pages, aucun numéro de page libre, aucune URL signée. `SourceCitee.image_disponible` (sans lire le
  Storage) et `description_page` (400 caractères au plus, passage `visuel` hors quarantaine de la tentative courante)
  sont calculés en une requête groupée par `documents.service.lire_pages_citees`.

## Recherche et génération en flux (story 3.2)

Aucune migration. `chat.pipeline.executer(question, contexte, ports, traceur)` (sans écriture, `traceur` facultatif et
sans effet) enchaîne : `etape` `recherche` (`nb_documents`) -> embedding (`Embedder`) -> `Retriever` -> 5 premiers
passages de la fusion RRF -> `etape` `generation` (`decision: cours`) -> `jeton` par fragment -> `fin`
(`message_id`, `statut`, `decision`, `issue`, `web_non_consulte`, `sujet_sensible`). Aucun passage : pas de génération,
`fin` avec `issue: AUCUNE_SOURCE_FIABLE`. Pannes : `erreur` `RECHERCHE_INDISPONIBLE` (Embedder ou pgvector, 10 s, un
nouvel essai) et `FOURNISSEUR_IA_INDISPONIBLE` (premier jeton absent 20 s après un nouvel essai,
coupure : le texte reçu est conservé, message `erreur`) ; crédit du fournisseur épuisé (tout `402`, ou quota ou facturation,
aucun nouvel essai) : `erreur` `IA_CREDIT_EPUISE` (« Ragsco est temporairement indisponible. Votre question est conservée, réessayez plus tard. », question gardée dans sa bulle, sans « Renvoyer » ; pendant la reprise après un refus du fondement, la
Réponse refusée est écrite `retiree` vide puis ce même code est émis) ; écriture finale refusée (Session supprimée) :
`erreur` `SESSION_SUPPRIMEE`, rien d'écrit.

- Port `Retriever` (`app/ports/retriever.py`), adaptateur `app/adapters/pgvector/` : 50 candidats vectoriels (cosinus)
  et 50 plein texte (`websearch_to_tsquery('french', …)` sur `passages.recherche`), fusion RRF (`RRF_CONSTANTE` = 60), 20
  passages au plus, filtre de contrat sur chaque requête (Document `actif`, indexation `termine`, tentative courante,
  hors quarantaine, `EMBEDDING_MODELE` courant). Scans itératifs HNSW par transaction (`SET LOCAL hnsw.iterative_scan`,
  `vector` 0.8+) ; sinon `hnsw.ef_search` = `HNSW_EF_SEARCH_REPLI` et un avertissement (version de `vector` journalisée par
  l'indexation au démarrage, lue à la première recherche).
- `LLMClient.generer_flux` (adaptateur OpenAI par httpx, `stream: true`, modèle `MODELE_PRINCIPAL`, aucun outil) et
  `usage` facultatif ; prompt versionné `app/prompts/reponse_v1.py` ; blocs de données par la seule fonction
  `chat.blocs.blocs_de_donnees`.
- Configuration : `MODELE_PRINCIPAL`, `RECHERCHE_CANDIDATS`, `RECHERCHE_PASSAGES_MAX`, `RRF_CONSTANTE`,
  `PASSAGES_RETENUS`, `PASSAGE_PROMPT_LONGUEUR_MAX_CARACTERES`, `RECHERCHE_DELAI_SECONDES`,
  `PREMIER_JETON_DELAI_SECONDES`, `LLM_DELAI_INACTIVITE_FLUX_SECONDES`, `HNSW_EF_SEARCH_REPLI`.
- Contrat des événements : `backend/contrats/evenements-sse.schema.json` (voir `backend/contrats/README.md`).

## Réécriture de la question avec le contexte de la Session (story 3.6)

- Ordre des opérations de `POST /api/v1/sessions/{id}/messages` : validation d'entrée -> `ContexteSession` (construit UNE
  fois par `sessions.service.construire_contexte` : les `CONTEXTE_MESSAGES_NOMBRE` (6) derniers messages `ok` de la
  Session, chronologiques, `retiree`/`interrompue`/`erreur`/`en_generation` exclus AVANT de compter, requête bornée à la
  Session et au propriétaire, `resume` vide jusqu'à la story 4.4) -> réécriture (si le contexte porte des messages) ->
  création des deux messages en une transaction -> flux -> recherche -> génération.
- Réécriture (remplacée par la classification de la story 5.1, voir plus bas) : `chat.service.analyser_question` (appel systématique ;
  sans contexte la question d'origine sert de question de recherche) -> `chat.pipeline.classer` ->
  `LLMClient.classer_question` (`MODELE_PETIT`, `LLM_DELAI_PETIT_SECONDES` = 15 s par appel, un nouvel essai, JSON
  strict `{"question_autonome": string}`, prompt `reecriture_v1`, supprimé depuis, remplacé par `backend/app/prompts/classification_question_v1.py`, contexte et question dans des
  blocs de données délimités par `chat.blocs.blocs_de_reecriture`). `chat.pipeline.valider_reecriture` (point d'accrochage
  unique) : 1 à 500 caractères, non vide. Échec (sortie non conforme après le nouvel essai, délai, quota) :
  `503 FOURNISSEUR_IA_INDISPONIBLE` en JSON AVANT le flux, aucun message écrit, jamais de repli sur la question d'origine.
- `chat.pipeline.executer(..., question_autonome=...)` émet `etape` `analyse` en premier, cherche avec la question
  autonome, génère avec la question d'origine et le contexte (bloc d'historique), et expose la question autonome au
  `traceur` facultatif (`traceur.enregistrer("question_autonome", texte)`). La question enregistrée et affichée reste celle
  de l'Étudiant. Les journaux ne contiennent jamais le texte de la question ni de la réécriture.
- Configuration : `CONTEXTE_MESSAGES_NOMBRE` (6), `CONTEXTE_MESSAGE_PLAFOND_CARACTERES` (1500 : plafond d'un message
  injecté dans un prompt). `REECRITURE_MARGE_SECONDES` (4 : plafond global = 2 x délai du petit modèle + marge). La route ne tient aucune connexion du pool pendant la réécriture et répond `409` à un rejeu avant d'appeler le petit modèle. Aucune migration ; le contrat SSE connaissait déjà `etape` `analyse`.

## Réponses de conversation (story 9.1)

- Avec `TUTEUR_CONVERSATION=true` (éteint par défaut, voir [Garde-fous](garde-fous.md)), `AnalyseQuestion` puis `DemandeReponse`
  transportent l'`intention`. `salutation`, `remerciement` ou `presentation` : `chat.pipeline.executer` émet `etape` `analyse`, un
  `jeton` portant le texte préécrit (`chat.conversation`) puis `fin` (`statut` `ok`, `decision` nul, `issue` `ok`,
  `web_non_consulte` et `sujet_sensible` faux). Aucun appel à l'Embedder, au Retriever, au reclasseur, à la notation, au web, à la
  génération ni au contrôle du fondement, aucune Source, même sans aucun Document. Exception, en amont de la réponse : un message
  de conversation classé `hors_cadre` au niveau du refus passe par la contre-vérification par le cours (`verifier_couverture` :
  Embedder, Retriever, reclasseur, notation), car elle décide du refus, qui garde la priorité.
- La présentation ajoute « Matières disponibles : … » (`lister_matieres`, lecture bornée à 3 s, noms assainis, 50 au plus) ; aucune
  matière ou lecture en échec : la phrase est omise.
- En base, `decision` et `issue` sont tous deux nuls (contrainte de la migration `0012`, aucune nouvelle migration) : `chat.service`
  n'écrit pas `issue` quand `decision` est nul. Le rejeu redonne `issue` `ok`.
- Régénération et relance : la classification est refaite et la même voie s'applique. Limites de débit inchangées.

## Complément hors des cours (story 9.2, volet backend)

- Interrupteur `TUTEUR_COMPLEMENT` (éteint par défaut ; éteint : prompts, schémas, décision, appels web, contrôles, texte écrit et empreintes
  d'évaluation inchangés). Allumé : `classification_question_v5` rend aussi `propre_a_la_classe` et `besoin_web`, transportés par
  `AnalyseQuestion` puis `DemandeReponse` jusqu'à `chat.pipeline.executer` (régénération, relance et rejeux d'évaluation compris) ; la notation
  est `notation_v3` (pour une demande de définition, un passage qui utilise la notion sans la définir est noté 2 au plus). `decider` est inchangée.
- Routage : `propre_a_la_classe` (prioritaire) : ni web ni complément, prompts de cours (`reponse_v5`, `reponse_v6`), décision `web` : aveu
  `AUCUNE_SOURCE_FIABLE`. Sinon `besoin_web` : parcours web habituel, sans complément. Sinon : le port `WebSearch` n'est jamais appelé,
  génération avec `reponse_v8` (`reponse_v9` avec images), y compris sans passage (décision `web`, aucun passage trouvé, aucun Document
  interrogeable : alors ni embedding ni recherche), `fin` `issue` `ok`.
- Marqueur `[[HORS_COURS]]` (`chat.complement`, fonctions pures) : reconnu seulement s'il apparaît une seule fois, seul sur sa ligne (trois
  espaces de tête au plus) et hors bloc de code. Texte écrit : partie cours, ligne vide, marqueur, complément ; marqueur puis complément sans
  partie cours ; complément vide : marqueur supprimé. Tout `[n]` est retiré du complément selon la règle des citations (un numéro dans du code,
  ou collé à un mot comme `tab[1]`, n'est pas une citation : il reste). Marqueur répété ou mal formé, ou complément non admis : tout le texte
  est la partie cours et le marqueur en est retiré. Les variantes proches (casse, espace ou tiret, barres obliques d'échappement) ne sont jamais
  reconnues et sont retirées du texte écrit (même motif que la neutralisation des données). Un complément sans aucune lettre ni aucun chiffre
  (filet, bloc de code vide, caractères invisibles) compte pour vide. Le marqueur reste en base : l'interface (story 9.3) s'en sert pour afficher le bloc, aucune
  migration. La contrainte de la migration `0014` admet déjà `web` / `ok` sans Source.
- Réponses `interrompue` ou `erreur` : l'`etape` `generation` porte en interne `ModeComplement` ; `chat.service` normalise le marqueur du texte
  partiel (un début de marqueur en fin de texte disparaît).
- Les blocs de données de la génération (passages, web, historique, résumé), la question et la réponse refusée d'une reprise sont débarrassés du
  marqueur (casse, espaces et homoglyphes compris).
- Limite connue : le code garantit la séparation, pas que le modèle ne place jamais dans le complément une affirmation sur le cours ; seul le
  prompt l'interdit (mesure prévue à la story 9.7). Voir [Garde-fous](garde-fous.md) pour les contrôles.

## Complément hors des cours : affichage (story 9.3)

- Mêmes règles de reconnaissance que le serveur : marqueur exact, une seule fois, seul sur sa ligne (trois espaces avant au plus), hors
  code. Sinon aucun bloc, et le client retire de l'affichage chaque occurrence exacte hors code ; il laisse celles qui sont dans du code.
  Un complément sans aucune lettre ni aucun chiffre ne donne pas de bloc.
- En direct, le client affiche les jetons bruts et ne les remplace pas à `fin` : il rejoue le retrait des `[n]` du complément et masque
  un début de marqueur en fin de texte (génération : dès `[[` ; réponse interrompue ou en erreur : de même).
- Une réponse qui porte le marqueur hors code n'est jamais annoncée comme venant du web (phrase « Vos cours ne couvrent pas cette
  question. Voici ce que dit le web. » omise) ; sans marqueur, règle de la story 3.11 inchangée.
- Aucun autre écran n'affiche le texte d'une réponse (la liste et la recherche de Sessions ne montrent que les titres, tirés de la
  question ; le panneau d'extrait montre les Sources).
- Limite, avec `TUTEUR_COMPLEMENT` allumé, le direct et le rechargement diffèrent dans du code. Le texte enregistré par le serveur perd
  toute occurrence du marqueur et de ses variantes, même dans du code : visible en direct, elle disparaît au rechargement. Le serveur ne
  protège des retraits de `[n]` que les blocs clôturés et le code en ligne, pas le code indenté : un `[n]` du complément dans du code
  indenté, que le client garde, est retiré du texte enregistré (dans la partie cours, la règle des citations s'y applique aussi). Les
  tests du client ne reprennent donc pas tous les résultats attendus des tests du serveur.
- Autres limites : les variantes proches du marqueur (casse, espace, échappement), retirées par le serveur, ne le sont pas par le client : en
  direct seulement, elles resteraient visibles jusqu'au rechargement. Quand le complément n'est pas admis (le serveur retire alors le
  marqueur du texte enregistré), un marqueur écrit malgré tout par le modèle ouvrirait un bloc en direct, absent au rechargement.

## Exercice apporté par l'étudiant (story 9.4)

- Actif seulement si `TUTEUR_COMPLEMENT` et `TUTEUR_EXERCICE` sont allumés (les deux éteints par défaut). Inactif : prompts, schémas, limites,
  requêtes SQL, contrat de comportement et empreintes d'évaluation sont ceux d'avant ; la colonne `messages.est_enonce` n'est ni lue ni écrite
  (le code fonctionne sans la migration `0028`). Seul ajout visible : `longueur_max_question` dans `/api/v1/me`.
- Classement `classification_question_v6` (v5 conservée) : intentions `exercice` (le message apporte un énoncé) et `suite_exercice` (demande
  sur l'énoncé en cours). Le message est classé entier ; le début de l'énoncé en cours (2 000 caractères) arrive dans un bloc non fiable.
- Énoncé en cours : dernier message `est_enonce` de la Session jusqu'à la question traitée (`sessions.service.etat_enonce`). La colonne est écrite
  à la création d'une question classée `exercice`, jamais modifiée. La règle d'intention unique est `chat.exercice.resoudre` (service et rejeux) :
  `suite_exercice` sans énoncé vaut `question` ; une question déjà écrite et marquée reste un énoncé ; une relance ou une régénération ne crée
  jamais d'énoncé (un classement `exercice` y vaut `suite_exercice`), et un long message déjà accepté reste une demande sur l'énoncé.
- Longueur : 12 000 avant le classement, puis `422 QUESTION_TROP_LONGUE` (rien d'écrit) au-delà de 2 000 pour toute autre intention, après les
  refus et la confirmation de données personnelles. La recherche, le reclassement et la notation reçoivent 2 000 caractères au plus.
  Interrupteur éteint après coup : régénérer une question enregistrée de plus de 2 000 caractères reçoit ce même refus, avant tout appel de
  modèle et sans rien écrire (elle serait tronquée et pourrait remplacer une bonne réponse).
- Premier message d'une Session sur la voie de l'exercice : la recherche utilise `question_autonome` (les notions à chercher) après le même
  contrôle que la réécriture (`pipeline.autonome_retenue`, service et rejeux) ; vide, non conforme ou suspecte, elle est abandonnée sans échec
  et la recherche part des 2 000 premiers caractères. Hors de cette voie, sans contexte, elle reste ignorée.
- Demande sur l'énoncé en cours : un bloc non fiable de plus porte la dernière réponse du contexte, 12 000 caractères au plus, en gardant sa
  fin et ses 1 000 premiers caractères (l'historique ne garde que le début de chaque message) : « la suite » reprend là où elle s'est arrêtée.
- Exposants et indices : dans l'énoncé, la dernière réponse et la demande à la génération, et dans le message et l'extrait montrés au
  classement actif, ils sont écrits `^2`, `^(-3)`, `_2`, `_(n)` avant la neutralisation. Si cette écriture faisait manquer un seul retrait, le
  texte est neutralisé sans elle. Le texte enregistré reste celui de l'étudiant.
- Génération : voie du complément (découpage, contrôles et reprise de la story 9.2) avec `reponse_v10` (`reponse_v11` avec images), quelles que
  soient `propre_a_la_classe` et `besoin_web`, sans recherche web. L'énoncé entier est dans un bloc non fiable, neutralisé, au-delà même des 6
  messages du contexte ; dans l'historique il reste plafonné comme tout message. Quand le message est l'énoncé, la place de la question porte une
  phrase fixe (`DEMANDE_SUR_ENONCE`) : l'énoncé n'est donné qu'une fois. Sortie bornée par `EXERCICE_MAX_TOKENS` (6 000), reprise comprise.
- Fin de réponse, après les contrôles : phrase de coupure si le flux s'est arrêté faute de place (`finish_reason` `length`,
  `LLMReponseCoupee` ; sur les autres voies, c'est toujours une panne), puis phrase de vérification si un complément existe. Un flux coupé avant
  tout texte reste une panne, sans nouvel essai sur cette voie (le même appel serait facturé deux fois) ; la consommation d'un flux coupé est
  relevée avant l'erreur. Une réponse coupée passe les mêmes contrôles : coupée avant la première citation, elle est retirée. Un bloc de code
  resté ouvert est fermé avant les phrases ; une ligne de code en ligne (trois accents graves refermés) n'ouvre pas de bloc.
- Suppression de la Session, de l'historique ou du compte : l'énoncé disparaît avec ses messages.
- Évaluation : configuration (donc empreinte) enrichie seulement actif (`classification_question_v6`, `reponse_v10`, `exercice_max_tokens`) ;
  les rejeux transmettent l'énoncé en cours.
- Limites connues, à mesurer à la story 9.7 : les passages et l'historique restent normalisés NFKC (`x²` y devient `x2`) ; hors du code, un
  texte entre crochets fait de nombres (`[0, 1]`) est retiré de la solution comme une citation (le prompt demande de l'écrire en code) ; le
  contrôle de recopie porte aussi sur la solution (un exercice tiré d'un cours indexé peut être retiré s'il est recopié) ; quand la Session a
  un contexte, un modèle de classement qui recopierait l'énoncé dans `question_autonome` (500 caractères au plus) donnerait un `503`.

## Socle de l'agent (story 9.5)

- `app/modules/chat/agent.py` : boucle en Python, sans framework, branchée à la conversation pour le quiz et sa correction seulement
  (story 9.6, section suivante). `TUTEUR_AGENT` (éteint par défaut) allumé seul ne change rien ; éteint, la boucle ne fournit aucun outil
  au modèle.
- Port `LLMClient.appeler_avec_outils(messages, outils, max_tokens)` : appel **non diffusé** du modèle principal (`/chat/completions` avec
  `tools`, absent quand aucun outil n'est déclaré ; `outils_interdits` ajoute `tool_choice: "none"`), un seul essai, consommation signalée, crédit épuisé et refus typés comme ailleurs.
  Réponse lue strictement : un seul choix, `finish_reason` `stop` (sans demande d'outil) ou `tool_calls` (avec) ; `length` est une réponse
  coupée, toute autre fin une panne, toute autre forme une sortie non conforme.
- Liste fermée : `chercher_cours`, `expliquer`, `creer_quiz`, `corriger`, `aider_exercice` (seul le premier existe). Seuls les outils du
  `RegistreOutils` de la demande sont déclarés et exécutables. Arguments : objet JSON à schéma strict (champs exacts, types, bornes,
  aucune clé dupliquée) ; identité, droits et Session viennent du `ContexteDemande` construit par le serveur, jamais d'un argument. Tous
  les appels d'un tour sont validés avant d'en exécuter un : sinon rien n'est exécuté (`non_conforme`).
- `chercher_cours(requete)` (500 caractères au plus) : `pipeline.rechercher_dans_les_cours`, les étapes du pipeline (écart des
  instructions déguisées, reclassement facultatif, notation, sélection et plafonds), lecture seule, aucun web. La boucle encadre tout
  résultat en bloc de données non fiable et neutralisé (`chat.blocs`) ; un passage garde le même numéro sur toute la demande et
  `ResultatAgent.passages[n - 1]` est le passage `[n]`.
- Bornes : `AGENT_APPELS_MAX` appels au modèle principal par message (1 à 4), 4 outils exécutés au plus (un appel de trop reçoit un résultat
  qui dit qu'il n'a pas été exécuté) ; au dernier appel permis, ou quand plus aucun outil n'est exécutable, aucun outil n'est utilisable
  (rien n'est déclaré sans échange d'outils dans les messages ; sinon les outils restent déclarés avec `tool_choice: "none"`), et
  sans texte la demande finit avec une phrase fixe (`plafond`). `AGENT_DELAI_MAX_SECONDES` (120) couvre appels et outils (`delai`, phrase
  fixe). L'appel au modèle a ce même délai ; ceux de la recherche restent ceux du pipeline.
- `ResultatAgent` : `issue` (`reponse`, `plafond`, `delai`, `panne` avec `credit_epuise`, `non_conforme`), `texte`, `passages`, `appels`.
  Un texte accompagnant une demande d'outils est ignoré ; aucun texte n'est diffusé. Une annulation (arrêt demandé) se propage toujours.
- Étapes : le rappel `etape` reçoit chaque appel du modèle et chaque outil (nom) ; le traceur reçoit `agent_etapes`, la liste cumulée.
  Aucun texte de question, de passage, de réponse ni d'argument dans les journaux.
- Prompt `agent_v1` (canari, contenu non fiable) : prompt par défaut de la boucle ; la voie du quiz fournit les siens.
- À vérifier sur le réel avec OpenRouter (story 9.7) : `tool_choice: "none"` avec un échange d'outils dans les messages ; `strict: true`
  et les appels parallèles ; les valeurs de `finish_reason` (`stop` accompagné de demandes d'outils est refusé) ; `max_tokens` ; les
  données de raisonnement à renvoyer d'un tour à l'autre (aucune ne l'est aujourd'hui).

## Quiz et correction (story 9.6)

- Actif seulement si `TUTEUR_AGENT`, `TUTEUR_COMPLEMENT` et `TUTEUR_EXERCICE` sont allumés (tous éteints par défaut). Inactif : prompts,
  schémas, requêtes SQL, contrat et empreintes d'évaluation sont ceux d'avant ; la colonne `messages.est_quiz` n'est ni lue ni écrite (le
  code fonctionne sans la migration `0029`). `/api/v1/me` et le compositeur sont inchangés.
- Classement `classification_question_v7` (v6 conservée) : intentions `quiz` et `reponse_quiz`. Le début du quiz en cours (2 000
  caractères) arrive dans un bloc non fiable. Les refus et la confirmation de données personnelles gardent la priorité ; les deux
  intentions gardent la limite de 2 000 caractères.
- Quiz en cours : la réponse `ok` non masquée, de décision `cours`, au dernier message `est_quiz` de la Session jusqu'à la question traitée
  (`sessions.service.etat_quiz`). Dernier quiz sans une telle réponse (panne, retrait, arrêt, aveu, phrase fixe) : aucun quiz en cours,
  jamais un quiz plus ancien. La règle d'intention est `chat.quiz.resoudre_intention` (service et rejeux) : `reponse_quiz` sans quiz en cours
  vaut `question` ; un message marqué reste `quiz` (relance, régénération) ; une relance ou une régénération ne crée jamais de demande de
  quiz (un classement `quiz` y vaut `reponse_quiz`).
- Voie `chat.voie_agent` : seul outil `chercher_cours`, 5 passages au plus numérotés de 1 à 5, prompts `agent_quiz_v1` ou
  `agent_correction_v1`. Le résultat qui remplit la limite le dit ; ensuite aucun outil n'est exécuté (ni embedding ni notation) et aucun
  n'est utilisable à l'appel suivant. La voie exige `AGENT_APPELS_MAX` de 2 au moins (sinon démarrage refusé). Sans notion dans la demande
  ni dans la conversation, le prompt fait chercher les principales notions des cours, sans demander d'abord le sujet.
- Quiz d'une question à la fois : seule la réponse à une demande de quiz devient le quiz en cours ; « question suivante » est donc classé
  `quiz`. Le prompt écrit une seule question, numérotée à la suite de celles que montre la conversation, et invite à écrire
  « question suivante » (la correction aussi).
- Correction : chaque réponse doit citer au moins un passage pour passer le contrôle des Sources. Le prompt ne demande donc jamais de
  précision seule : des réponses sans numéros sont lues dans l'ordre des questions encore sans réponse (dit en une phrase), et une réponse
  que les passages ne permettent pas de juger est signalée avec le passage le plus proche, cité.
- À la correction, le quiz en cours (12 000 caractères au plus, sans ses anciens numéros) est fourni dans un bloc non fiable, en plus de
  la demande. Aucun web, aucune image, aucun score enregistré.
- Événements existants seulement : `etape` `analyse`, `etape` `recherche` à chaque exécution de l'outil, `etape` `generation` (décision
  `cours`), `etape` `verification`, puis UN `jeton` portant la réponse entière, `sources` et `fin`. Aucun texte n'est diffusé avant les
  contrôles (ceux d'une réponse sans complément, `empreintes_agent()` et `empreintes_quiz()` comprises, exemples cités exclus), sans
  reprise. L'interface les affiche sans changement : une ligne par recherche, la ligne « Vérification de la réponse », puis la réponse (ou
  le bandeau de retrait) ; « Arrêter » reste disponible pendant toute la demande.
- Issues : aucun passage servi (ou aucun Document interrogeable, sans appel de modèle) : aveu `web` / `AUCUNE_SOURCE_FIABLE`, la phrase du
  modèle n'est pas montrée ; plafond d'appels ou `AGENT_DELAI_MAX_SECONDES` : la phrase fixe est la réponse (`ok`, décision nulle, sans
  Source) ; panne : `erreur` (`RECHERCHE_INDISPONIBLE`, `IA_CREDIT_EPUISE` ou `FOURNISSEUR_IA_INDISPONIBLE`) ; arrêt : la boucle est
  annulée et attendue, réponse `interrompue` sans texte. Le délai de la génération (`GENERATION_DELAI_MAX_SECONDES`) couvre le tout.
- Évaluation : configuration (donc empreinte) enrichie seulement actif ; les rejeux transmettent le quiz en cours (`quiz` d'un cas), et
  une demande de quiz le remplace quelle que soit son issue (`ResultatRejeu.demande_de_quiz`).
- Les contrôles de sortie s'exécutent après `AGENT_DELAI_MAX_SECONDES` : la marge sous `GENERATION_DELAI_MAX_SECONDES` doit les couvrir.
- À mesurer à la story 9.7 : le contrôle du fondement (`fondement_v4`) juge des questions et des corrections, ce pour quoi il n'a pas été
  écrit (retraits à tort possibles), et ne reçoit des réponses de l'étudiant que la question de recherche ; des réponses très courtes
  pourraient être classées `hors_cadre` ; la borne de sortie est `GENERATION_MAX_TOKENS` (un long quiz demandé serait une panne).
- Aussi à mesurer à la story 9.7 : la vérification des faits sur des quiz à choix multiples dont les propositions fausses le sont
  volontairement ; une coupure à `GENERATION_MAX_TOKENS` signalée comme une panne du fournisseur ; la correction d'un quiz sur deux sujets
  avec la limite de 5 passages ; une régénération qui finit sur la phrase de plafond ou de délai remplace un bon quiz.

## Notation des passages et décision cours / mixte / web (story 3.7, volet backend)

- Migration `0012_decision_reponse.sql` (l'epic prévoyait `0011`, déjà prise) : `messages.decision` (`cours|mixte|web`) et
  `messages.issue` (`ok|AUCUNE_SOURCE_FIABLE`), nulles pour les messages `utilisateur`, les messages existants et toute réponse
  non finalisée `ok` ; le trigger de transitions de `0011` est remplacé (`CREATE OR REPLACE`) et `UPDATE (decision, issue)` est
  accordé à `ragsco_app`. Jamais appliquée au Supabase réel par la session de développement.
- `finaliser_message_assistant` écrit `decision` et `issue` avec le texte et le statut (valeurs de l'événement `fin`) ;
  `GET /api/v1/sessions/{id}/messages` les renvoie (`null` pour une question, une réponse interrompue ou en erreur).
- Port `Reranker` (`app/ports/reranker.py`) et adaptateur `RerankerPetitModele` : UN appel `LLMClient.noter_passages`
  (`MODELE_PETIT`, 15 s, un nouvel essai ; JSON strict `{"notes": [{indice, note}]}`, prompt `app/prompts/notation_v1.py`,
  passages en blocs de données par `chat.blocs.blocs_de_notation`). Note hors 0..3, indice inconnu ou dupliqué, passage
  manquant = 0 ; sortie entièrement non conforme = 0 pour tous ; petit modèle indisponible = `erreur` `panne`
  `FOURNISSEUR_IA_INDISPONIBLE`.
- `chat.pipeline.executer` : 20 passages -> notes -> 5 passages au plus choisis par MMR (voir plus bas) -> `etape` `notation`
  (`nb_passages`, `nb_documents` distincts) -> `decider(notes)` (fonction unique) -> `etape` `generation` (`decision`) ->
  génération sur les passages retenus (`cours`, `mixte`) ou, pour `web` et pour « aucun passage », aucune génération :
  `fin` `decision: web`, `issue: AUCUNE_SOURCE_FIABLE`, message `ok` vide. Le traceur facultatif reçoit `passages_fusion`,
  `notes`, `passages_retenus`, `decision`, et `similarite_max` (similarité cosinus maximale question / passages de la recherche
  vectorielle, `PassageTrouve.similarite_question`, `None` pour un passage du seul plein texte ; enregistrée, jamais un seuil).
- Couverture par le cours (2026-11-24) : `chat.pipeline.classer` contre-vérifie une classification `hors_cadre` au niveau du refus
  par `verifier_couverture` (mêmes étapes que la recherche et la notation, sans génération ni écriture, délai global
  `COUVERTURE_DELAI_SECONDES`) ; au moins une note >= 1 ou panne : `ok`. Trace `couverture` (`PipelineReel.classer` transmet son
  traceur). Détail : `docs/technique/garde-fous.md`.
- Reranker croisé (*cross-encoder*, 2026-11-24), facultatif : port `Reclasseur` (`app/ports/reclasseur.py`, distinct du port
  `Reranker` de notation), adaptateur `app/adapters/openrouter_reclasseur.py` (`POST {RERANKER_URL_BASE}/rerank` d'OpenRouter,
  corps `{model, query, documents, top_n}`, tout statut 2xx accepté, clé `OPENROUTER_API_KEY` en en-tête seulement, adresse
  `https://` exigée au démarrage quand il est actif), faux `app/adapters/simules/reclasseur.py`. Actif par défaut
  (`mongodb/rerank-2.5-lite`) dès qu'une clé `OPENROUTER_API_KEY` est présente (`Settings.reranker_actif`) ;
  `RERANKER_MODELE=aucun` pour le désactiver (vide = défaut, comme toute variable) ; modèle sans clé : inactif, un avertissement au démarrage, jamais de refus. Inactif :
  aucun appel, tous les passages notés dans l'ordre RRF. Les tests le désactivent (`RERANKER_MODELE` vide dans `conftest.py`). Placé APRÈS l'écart des instructions
  déguisées (story 5.9 : un passage écarté n'est jamais envoyé) et AVANT la notation : il reçoit la question de recherche
  (réécrite) et les passages restants (au plus `RECHERCHE_PASSAGES_MAX`, texte plafonné à `NOTATION_PASSAGE_PLAFOND_CARACTERES`),
  et n'en garde que `RERANKER_GARDES` dans l'ordre de son score continu ; le petit modèle note ensuite ces seuls passages (règle
  cours / mixte / web, `decider`, MMR et prompts inchangés ; le départage à note égale du MMR suit l'ordre de la liste, donc celui
  du reranker ; `rang` reste le rang RRF). Jamais bloquant : panne, délai (`RERANKER_DELAI_SECONDES`, aucun nouvel essai ; le
  délai propre de l'adaptateur est inférieur d'une demi-seconde), 429, réponse illisible ou incohérente (indice hors plage ou en
  double, score non numérique, liste vide ou incomplète) -> tous les passages restants sont notés dans l'ordre RRF. Journal : le
  seul motif sûr de l'adaptateur (type d'erreur ou statut HTTP ; 401 et 403 en ERROR, clé erronée ou révoquée, le reste en
  WARNING), jamais la question, un passage, la clé ni un détail d'exception. Traceur : `passages_fusion` reste la liste RRF
  (après l'écart, AVANT le reclassement), `passages_reclasses` (identifiants dans l'ordre) seulement quand le reclassement a
  servi, `reclassement` = `desactive`, `ok` ou `repli:<type d'erreur ou statut>`. L'évaluation réelle branche le reranker comme
  `app.main`, et son modèle entre dans l'empreinte de configuration quand il est branché. Payant avec
  `mongodb/rerank-2.5-lite` : environ 0,012 centime par question (une mesure, 2026-11-24) ; latence : 0,6 à 1,2 s pour 20 passages de
  ~1200 caractères (une mesure ; borne : `RERANKER_DELAI_SECONDES`) ; le modèle est routé par OpenRouter vers son fournisseur
  (MongoDB/Voyage AI) : la question réécrite et les passages y sont envoyés. Alternative possible : `nvidia/nemotron-3.5-rerank-8b:free`
  (gratuit, mais limité en débit : 429 à chaque appel le 2026-11-24).
- Règle de décision (`decider`, sur TOUTES les notes, pas seulement les retenus ; révisée le 2026-11-24) : au moins un passage
  noté 3 -> `cours` ; aucun 3 mais au moins une note de 1 ou 2 -> `mixte` ; aucune note au-dessus de 0 -> `web`. Deux
  passages notés 2 ne suffisent plus pour `cours` : c'étaient souvent les versions `texte` et `visuel` de la même page, et
  le web n'était pas consulté alors que le cours ne contenait pas la réponse (Q014).
- Sélection des passages retenus (`retenir_passages`, MMR, 2026-11-24) : candidats = notes > 0, au plus
  `min(PASSAGES_RETENUS, 5)`. Score d'un candidat `i` = `λ · note_i / 3 − (1 − λ) · max ressemblance(i, j retenu)`, égalité :
  note la plus haute puis rang RRF. Ressemblance : 1 pour deux passages de la même page (même Document, même page : les
  versions `texte` et `visuel` comptent comme identiques), sinon la similarité cosinus fournie par le `Retriever` (champ
  `PassageTrouve.similarites`), bornée à [0, 1], absente = 0. Trois phases : (a) MMR restreint aux passages notés 3 dont
  la page n'est pas encore représentée (chaque page portant un 3 garde un passage, dans la limite des places) ; (b) MMR
  restreint aux passages notés 2 ou plus d'une page pas encore représentée : aucune page n'est prise deux fois tant qu'une
  autre page notée 2 ou plus reste disponible, quelle que soit la similarité cosinus entre pages voisines ; (c) MMR sur tous
  les candidats restants, où le doublon d'une page retenue passe après une page nouvelle de même note. Les phases sont
  fixes : `MMR_LAMBDA` ne fait qu'ordonner les candidats à l'intérieur de chaque phase ; `MMR_LAMBDA` = 1 : ordre d'avant
  exactement (note décroissante, puis rang RRF, sans les phases). Les similarités sont calculées en base par l'adaptateur pgvector (`_SIMILARITES` : paires `1 - (a.embedding <=>
  b.embedding)` des seuls passages renvoyés, n·(n−1)/2 paires pour n <= `RECHERCHE_PASSAGES_MAX`), dans la transaction de
  recherche, sous un point de sauvegarde et un `statement_timeout` propre de 1,5 s (dernière requête de la transaction) : un échec donne des similarités vides (avertissement `Similarités des passages indisponibles` avec le seul
  type d'erreur) et la sélection ne garde que la règle « même page ». Aucun vecteur ne quitte la base.
- Configuration : `PASSAGES_RETENUS` (5), `MMR_LAMBDA` (0.7, entre 0 et 1, sinon démarrage refusé),
  `NOTATION_MARGE_SECONDES` (4 : plafond global = 2 x `LLM_DELAI_PETIT_SECONDES` + marge),
  `NOTATION_PASSAGE_PLAFOND_CARACTERES` (2000 depuis le 2026-11-25, égal au plafond de génération : avec 1200, 30 % des passages
  étaient notés sans leur fin).

## Vision au moment de la réponse (2026-11-22)

- Quand des passages `visuel` sont retenus, l'image WebP de leur page (`documents/<id>/pages/<n>`, lue par le port
  `FileStorage`) est jointe au message de génération, étiquetée « Image de la page du passage [n] » : le modèle lit lui-même
  graphiques, schémas et tableaux au lieu de la seule description écrite à l'import. Citations et sources sont inchangées.
- `chat.images_pages` : `choisir_pages` (passages `visuel` retenus, une image par page, dans l'ordre des passages,
  `REPONSE_IMAGES_MAX` au plus, 3 par défaut, 0 désactive) et `charger_images` (en parallèle, délai global de 3 s, signature
  WebP vérifiée). Une image absente, illisible ou en retard est ignorée : jamais de panne ni de retrait à cause d'elle.
- Prompts : `reponse_v6` (cours seuls) et `reponse_v7` (cours et web) avec images ; `reponse_v5` et `reponse_v4` sans image.
  Le contrôle du fondement reçoit exactement les mêmes images (`fondement_v4.SYSTEME_IMAGES`) ; sans image, ou pour le
  nouvel essai sans image, `fondement_v4.SYSTEME` (`fondement_v1` à `fondement_v3`, versions précédentes, sont conservées
  inchangées). Le traceur reçoit `images_jointes` (numéros des passages).

## Citations et sources de la réponse (story 3.8, volet backend)

- Migration `0013_sources_citees.sql` (l'epic prévoyait `0012`, déjà prise) : table `sources_citees` (`message_id` en
  `ON DELETE CASCADE`, `passage_id` et `document_id` en `ON DELETE SET NULL`, unicité `(message_id, ordre)`, `type`
  `cours|web|visuel`, intervalle d'Extrait `extrait_debut` / `extrait_fin`, jamais le texte), RLS « tout refuser », droits
  `SELECT, INSERT` seulement pour `ragsco_app`. La suppression d'un Document n'est jamais bloquée (les références passent à
  NULL, le nom du Document et la page restent figés). Jamais appliquée au Supabase réel par la session de développement.
- Prompt `app/prompts/reponse_v2.py` (la v1 est conservée) : passages numérotés de 1 à N (N <= 5) ; chaque affirmation tirée
  d'un passage porte `[n]` (`[1]`, `[2][3]`), jamais un numéro inexistant ni un nom de document, une page ou une URL.
- `chat.citations` : extraction des marqueurs (`[1]`, `[1][2]`, `[1, 2]`, `[1,2]`, espaces variables, tous entiers de 1 à 99 ;
  `[0]`, `[2024]`, `[9](url)`, `tab[1]` et ceux d'un code restent intacts), forme canonique `[1][3]` dans le texte enregistré,
  retrait des marqueurs invalides (texte des réponses sans Source : tous retirés), Extrait de 400 caractères au
  plus (limites de phrase, recouvrement lexical avec la question autonome, passage court pris entier). Le pipeline produit les
  Sources (événement interne `citations`, traceur : `sources`) ; `chat.service` les écrit avec le texte, le statut, la
  décision et l'issue dans UNE transaction (`sessions.service.finaliser_message(..., sources=...)`), puis émet `sources`
  (`{message_id, cours, web: []}`, seulement s'il y a une Source) AVANT `fin`. Échec de la transaction : `erreur` `panne`
  `SERVICE_INDISPONIBLE`, ni `sources` ni `fin`.
- `SourceCitee` (`sessions.schemas`, définition unique) sert à `sources` et à `GET /sessions/{id}/messages` (champ `sources`
  des réponses `ok`, triées par `ordre`, vide pour `retiree`). Les Extraits sont lus par `documents.service.lire_extraits`.

## Complément web (story 3.11, volet backend)

- Migration `0014_complement_web.sql` (l'epic prévoyait `0013`, déjà prise) : `messages.web_non_consulte` (booléen, faux par
  défaut, écrit à la finalisation ; trigger de transitions mis à jour et `UPDATE (web_non_consulte)` accordé à `ragsco_app`),
  `sources_citees.extrait_web` (400 caractères au plus), CHECK `messages_decision_issue_coherentes` recréé (couples `(cours, ok)`,
  `(mixte, ok)`, `(web, ok)` [web avec résultats], `(web, AUCUNE_SOURCE_FIABLE)`), CHECK de cohérence par type (Source web :
  titre, URL `http(s)`, domaine, ni passage ni Document ; cours et visuel : aucune URL). Jamais appliquée au Supabase réel par
  la session de développement.
- Ports `WebSearch` (`app/ports/web_search.py`) et `Redactor` (`app/ports/redactor.py`) ; adaptateur `app/adapters/tavily/`
  (httpx, 8 s par appel, un nouvel essai, 5 résultats, URL absolue `http(s)` sans identifiants, domaine déduit de l'URL, extrait
  de 400 caractères au plus, clé `TAVILY_API_KEY` dans l'en-tête seulement, jamais journalisée ; clé absente = indisponible) ;
  `RedactorDeterministe` (e-mails, numéros français et internationaux, suites de chiffres groupées ou longues).
- `chat.pipeline` : le web n'est consulté que pour `mixte` et `web`, après la notation, et jamais pour `cours`. La question de
  recherche passe par le `Redactor` ; pour `mixte`, un contexte est ajouté après la requête rédigée, lui aussi passé par le
  `Redactor`, pour donner le contexte du cours au service de recherche (Q086 : « famine » en ordonnancement, pas la famine
  humanitaire). Ce contexte est fait d'au plus 3 mots-clés générés à l'import (`documents.mots_cles`, ordre stocké, non vides, un
  mot-clé suspect au sens de `metadonnee_suspecte` écarté) du Document dominant des passages retenus (le plus fréquent, à égalité
  celui du premier passage), joints par des espaces ; s'ils forment un motif suspect une fois joints, ils sont tous écartés. Les
  mots-clés sont lus par `MotsClesDocumentsEnCache` (Documents actifs, 300 s, dernière valeur connue sur erreur, nouvel essai après
  30 s en cas d'échec), port facultatif `PortsPipeline.lire_mots_cles` câblé par `main`, attente bornée à 1 s : le rafraîchissement
  tourne dans une seule tâche de fond que ce délai n'annule pas, et une valeur expirée est servie pendant qu'il tourne. Port
  absent, lecture en échec ou en retard, ou aucun mot-clé utilisable : repli sur la matière dominante des passages retenus (la plus
  fréquente, à égalité celle du premier passage). Aucun contexte pour `web`. La requête rédigée est tronquée la première pour que le
  contexte tienne entier dans les 400 caractères ; les mots-clés sont retirés depuis la fin jusqu'à ce que le reste tienne ; si
  aucun ne tient ou si le `Redactor` échoue sur eux, repli sur la matière (mêmes règles), puis requête rédigée seule si la matière
  ne tient pas ou si sa rédaction échoue. Un échec du `Redactor` sur la question n'envoie rien.
  **Données transmises au fournisseur de recherche** : ces mots-clés sont générés par le petit modèle à partir du CONTENU des
  Documents de cours ; envoyés (après le `Redactor`) au service de recherche web avec la requête, ils constituent une donnée qui
  quitte le serveur vers ce fournisseur, au même titre que la matière : à reporter dans le registre des traitements et les notes
  sur les sous-traitants. `etape` `{etape: "recherche", source: "web"}` signale la
  consultation. Avec résultats :
  prompt `reponse_v3` (la v2 reste pour les cours seuls), deux blocs de données distincts (passages numérotés de 1 à N, résultats
  web de N+1 à N+M, sans URL), `fin` `mixte` / `ok` ou `web` / `ok`. `web` sans résultat : `AUCUNE_SOURCE_FIABLE`. Service
  indisponible : `mixte` répond sur les cours seuls (`fin.web_non_consulte = true`, aucune erreur), `web` donne
  `AUCUNE_SOURCE_FIABLE` avec `web_non_consulte = true`. Traceur : `requete_web` (la requête finale envoyée), `contexte_web` (`mots_cles` ou
  `matiere`, absent sans contexte ajouté ; jamais de texte), `resultats_web`, `web_non_consulte`. Une Réponse `mixte` qui ne cite aucune Source de cours mais au moins une Source web est traitée comme `web` au
  contrôle de sortie (contrôles déterministes seulement, trace `mixte_sans_cours`) ; sans aucune Source, elle est retirée.
- Citations : le type d'une Source vient de l'origine du numéro (cours ou web), jamais du texte du modèle ; les lignes web portent
  titre, URL, domaine et extrait figés (valeurs du service de recherche), écrites avec le message dans la même transaction. Une
  URL écrite par le modèle reste du texte et ne crée aucune Source. `sources` sépare `cours` et `web` ; `GET …/messages` renvoie
  `web_non_consulte` et les Sources web dans l'ordre.
- Durcissement : requête web de 400 caractères au plus, `[n]` des textes web rendus inertes, hôte validé (IDNA, ni IP ni
  `localhost`), `extrait_web_partiel` (extrait coupé par le serveur), trigger d'INSERT liant le type d'une Source à la décision.
- Configuration : `TAVILY_API_KEY`, `TAVILY_URL_BASE`, `WEB_DELAI_SECONDES` (8), `WEB_MARGE_SECONDES` (4), `WEB_RESULTATS_MAX`
  (5), `WEB_EXTRAIT_PLAFOND_CARACTERES` (400).

## Copier, régénérer et évaluer (story 3.12, volet backend)

- Migration `0015_actions_reponse.sql` (l'epic prévoyait `0014`, déjà prise ; jamais appliquée au Supabase réel par la session de
  développement) : `messages.remplace_message_id` (vers `messages`, `ON DELETE SET NULL`), `masquee` (booléen, faux par défaut),
  `evaluation` (`positive` ou `negative`, nulle par défaut) ; CHECK (lien, évaluation et masquage réservés aux réponses,
  ni évaluation ni masquage pour une réponse `en_generation`, pas d'auto-remplacement) ; trigger de transitions remplacé :
  évaluation d'une réponse finalisée non masquée, masquage d'une réponse seulement quand une réponse de remplacement de la même
  question est finalisée (`ok`, `retiree`, `interrompue`) dans la même transaction, mise à NULL du lien par `ON DELETE SET NULL` ;
  tout le reste reste refusé. `UPDATE (masquee, evaluation)` accordé à `ragsco_app` (jamais `remplace_message_id`).
- `POST /api/v1/sessions/{session_id}/messages/{message_id}/regenerate` (Étudiant actif) : même flux SSE que l'envoi d'une question
  (mêmes en-têtes, étapes, jetons, `sources`, `fin`). Autorisé pour la DERNIÈRE réponse de la Session, qu'elle soit `ok`, `retiree`,
  `interrompue` ou `erreur`. Ordre : contrôles et contexte arrêté à la question régénérée (sans la réponse remplacée) en connexion
  courte -> réécriture refaite (échec : `503 FOURNISSEUR_IA_INDISPONIBLE`, rien d'écrit) -> en UNE transaction (Session verrouillée,
  contrôles refaits) création d'une NOUVELLE réponse `en_generation` liée par `remplace_message_id` et par `message_utilisateur_id`
  à la même question, sans nouvelle ligne de question -> pipeline complet rejoué. À la finalisation (`ok`, `retiree`, `interrompue`,
  y compris coupure du client et balayage des orphelins) la même transaction masque l'ancienne réponse (jamais supprimée, Sources
  conservées) et appelle `sessions.service.invalider_resume` (point d'accroche sans effet avant la story 4.4) ; en `erreur`
  l'ancienne reste visible. Une régénération n'est pas une question : aucun compteur (epic 6).
- `PUT /api/v1/sessions/{session_id}/messages/{message_id}/evaluation` `{evaluation: "positive" | "negative" | null}` : idempotent,
  `null` retire ; réponse `{id, evaluation}`. Valeur hors énumération ou champ absent ou en trop : `422 REQUETE_INVALIDE`.
- `GET …/messages` ne renvoie plus les messages `masquee` et renvoie `evaluation`, `masquee` et `remplace_message_id`. L'évaluation
  n'est lisible que par le propriétaire de la Session (aucune route d'administration ne la renvoie ni ne la compte).
- Erreurs ajoutées à la table AD-29 : `404 MESSAGE_INTROUVABLE` (message inconnu, d'une autre Session, ou, pour l'évaluation, question
  de l'Étudiant ; `SESSION_INTROUVABLE` reste prioritaire) et `409 REGENERATION_IMPOSSIBLE` (régénération : message qui n'est pas une
  réponse, pas le dernier de la Session, `en_generation`, masqué ou déjà remplacé par une réponse `en_generation` ; évaluation :
  réponse `en_generation` ou masquée, une réponse remplacée n'étant plus modifiable).

## Document supprimé dans les sources (story 3.14)

- Migration `0016_citations_document_supprime.sql` (jamais appliquée au Supabase réel par la session de développement) :
  `GRANT UPDATE (passage_id, document_id)` sur `sources_citees` au rôle applicatif et trigger de non-réattribution (ces deux colonnes
  ne peuvent que passer à NULL). `sessions.service.purger_citations_document` est appelée dans la transaction 2 de la suppression
  d'un Document ; les Sources deviennent `etat = "document_supprime"` (sans extrait ni image) dès sa validation.

## Résumé glissant d'une Session (stories 4.3 et 4.4, volet backend)

- Migration `0018_resume_session.sql` (l'epic prévoyait `0016` ; jamais appliquée au Supabase réel par la session de développement) :
  `sessions.resume`, `sessions.resume_jusqu_au_message_id` (borne, `ON DELETE SET NULL`), `sessions.version_resume` (0 par défaut) et
  `messages.rang` (`GENERATED ALWAYS AS IDENTITY`, rempli pour les messages existants dans l'ordre chronologique), `GRANT UPDATE` des
  trois colonnes de `sessions` au rôle applicatif. Le résumé n'est dans aucun schéma de réponse de l'API.
- Après l'émission de `fin` d'une Réponse `ok`, `chat.service` lance en arrière-plan `sessions.service.planifier_resume` : dès que
  `RESUME_SEUIL` (10) messages `ok` ne sont pas résumés, le petit modèle résume les plus anciens SAUF les `RESUME_FENETRE` (6) derniers
  (30 au plus par appel, `RESUME_MESSAGE_TRONQUE` caractères chacun, marqueurs `[n]` retirés ; prompt `resume_v1`). Écriture : un seul
  `UPDATE … WHERE id AND proprietaire_id AND version_resume = :v` ; toute sortie non conforme, délai ou quota arrête la tâche sans rien
  écrire (journaux `resume_echec` / `resume_ignore`, sans texte). Aucune file : un résumé dû est rattrapé à la Réponse `ok` suivante.
- Le `ContexteSession` porte `resume` (lu dans la même instruction SQL que les 6 derniers messages) ; il est injecté dans un bloc
  délimité non fiable (plafond `RESUME_TAILLE_MAX`) pour la réécriture et la génération seulement, jamais au `Reranker`, à la
  recherche web ni aux journaux. Règle de l'AD-16 : résumé jusqu'à la borne + 6 derniers messages (les messages entre les deux sont
  repris au résumé suivant). `sessions.service.invalider_si_absorbe` (masquage d'un message `ok` de rang inférieur ou égal à la
  borne, dans la même transaction) appelle `invalider_resume` : résumé et borne à NULL, version incrémentée ; le résumé est ensuite
  recalculé depuis le début par lots de 30.
- Configuration : `RESUME_SEUIL`, `RESUME_FENETRE`, `RESUME_TAILLE_MAX`, `RESUME_MESSAGES_PAR_APPEL`, `RESUME_MESSAGE_TRONQUE`.

## Compteurs d'usage anonymes (story 6.1, volet backend)

- Migration `0025_compteurs.sql` (l'epic prévoyait `0022`, prise ; **non appliquée au Supabase réel par la session de développement : à appliquer par l'utilisateur**) : `compteurs_agreges` (`jour_utc`, `type`, `matiere_id`, `document_id`, `n` ; UUID nul quand le type ne porte ni Matière ni Document ; aucune clé étrangère, aucune colonne vers un profil, une Session ou un message) et `compteurs_profil` (`profil_id`, `nb_questions` : total à vie, sans date, supprimé avec le compte). RLS « tout refuser », droits du rôle applicatif : SELECT, INSERT et UPDATE de la seule colonne du compteur, jamais DELETE.
- Le module `admin` est l'unique écrivain de ces deux tables : `admin.service.enregistrer_evenement(unite_de_travail, type, matiere_id=None, document_id=None, profil_id=None)` (`INSERT … ON CONFLICT DO UPDATE SET n = n + 1`, dans la transaction reçue). Types fermés dans `app/modules/admin/evenements.py` (miroir du `CHECK`) : `question`, `question_matiere`, `document_cite`, `erreur`, `session_creee`. Compteurs append-only : jamais décrémentés, recalculés ni supprimés (la suppression d'une Session, de l'historique, d'un Document ou d'une Matière n'y touche pas).
- Points d'insertion (documentés en tête de `admin/service.py`) : `sessions.service.enregistrer_question` (`question`, et `session_creee` si la Session n'avait aucune question, même transaction que la paire de messages ; rien sur refus, confirmation en attente, limite, régénération, rejeu ni « Renvoyer ») ; `chat.service.FluxReponse._tenter` (`question_matiere` par Matière distincte et `document_cite` par Document distinct, à la finalisation `ok` de la première Réponse `ok` d'une question, Sources de cours et de vision seulement, même transaction) ; `erreur` hors transaction métier (`chat.service.analyser_question` pour le `503` avant le flux, `FluxReponse` pour une panne), son échec est journalisé et ne change aucune réponse. `sessions.service.finaliser_message` renvoie une `Finalisation` (vraie si la Réponse est écrite) dont `premiere_reponse_ok` est calculé dans la même transaction.
- Aucune route n'est ajoutée par cette story (le routeur `admin` est vide et non monté ; `openapi.json` et `schema.ts` inchangés). Vérification : `docker compose run --rm -T backend pytest -q tests/test_compteurs_usage.py`.
