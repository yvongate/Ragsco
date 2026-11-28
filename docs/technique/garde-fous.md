# Garde-fous, contrôle de sortie et rejeu

Référence technique du backend, déplacée du `README.md` racine (stories 5.1 à 5.9 et 5.11). La section « Rétention et purge » (story 5.10) reste dans le `README.md` : un test compare son bloc SQL à la migration `0024`. Texte inchangé. Retour : [README du dépôt](../../README.md), [index de la documentation](../README.md).

## Garde-fous d'entrée et limites de débit (stories 5.1 et 5.2, volet backend)

- Module `guardrails` : seul écrivain de `evenements_garde_fous` (migration `0021`, INSERT et SELECT seulement) et de `limites_debit`.
  `guardrails.service.journaliser(pool, type, motif=None)` écrit UNE ligne `(type, motif, jour)` (types et motifs de
  `guardrails/evenements.py`, miroir du `CHECK`) ; une panne d'écriture est journalisée techniquement sans changer la réponse.
  `guardrails.service.compter(connexion, portee, identifiant, limite, fenetre, sel)` : incrément atomique à fenêtre fixe (portées
  `ip`, `ip_profil`, `compte_question`), rend `(autorise, n, retry_after, premier_depassement)`.
- `backend/config/guardrails.yaml` (validé au démarrage, version journalisée) : catégories `injection`, `contenu_inacceptable`,
  `donnees_personnelles` (description injectée dans le prompt, `niveau_min` 2 sur 0..3), domaines de sujet sensible, contenus
  inacceptables ; une catégorie « detresse » ou inconnue empêche le démarrage.
- Chaque question (premier message compris) est classée ET réécrite par UN appel du petit modèle (`LLMClient.classer_question`, prompt
  `classification_question_v1`, JSON strict `{categorie, niveau, sujet_sensible, question_autonome}`) ; `etape` `analyse` est toujours
  le premier événement du flux. `injection` ou `contenu_inacceptable` au niveau voulu : `422 REFUS_GARDE_FOU` (corps identique), un
  événement `refus_injection` / `refus_contenu`, aucun message ni titre ; sortie non conforme ou délai : `503
  FOURNISSEUR_IA_INDISPONIBLE` ; crédit, quota ou facturation épuisé (tout `402`) : `503 IA_CREDIT_EPUISE`. Une réécriture avec délimiteur de bloc, jeton canari ou fragment du prompt système vaut `injection`.
  Régénération et relance : aucun refus de catégorie. `fin.sujet_sensible` reprend le drapeau de la classification.
- Limites (5.2) : par IP (`LIMITE_IP_PAR_MINUTE`, 300, middleware avant le jeton, `/health` exclu), par compte
  (`LIMITE_QUESTIONS_PAR_MINUTE`, 10 ; envoi et régénération sur le même compteur ; un rejeu d'un `client_message_id` existant n'est
  pas compté), flux simultanés (`FLUX_SIMULTANES_MAX`, 2 ; `FLUX_SIMULTANES_RETRY_AFTER_SECONDES`, 10) : `429 RATE_LIMITED`
  avec `retry_after` avant le flux. Base des limites indisponible (5 s) : `503 SERVICE_INDISPONIBLE` (échec fermé). Un événement
  `limite_minute` / `limite_ip` est journalisé une fois par fenêtre et par clé. `LIMITE_IP_ACTIVE=false` n'existe que pour les tests.

## Questions hors cadre (2026-11-22)

- Catégorie facultative `hors_cadre` de `guardrails.yaml` (retirer le bloc la désactive) : question sans aucun rapport avec les
  matières enseignées ni avec l'informatique. Prompt `classification_question_v2` (v1 conservée) : il reçoit les noms des matières,
  lus en base par `documents.service.NomsMatieresEnCache` (relus au plus toutes les 5 minutes) ; une question d'informatique, de
  méthode, une politesse ou une question de suite restent `ok` ; en cas de doute, `ok` ou un niveau faible.
- Au niveau `niveau_min` (2) : `422 HORS_CADRE` avant le flux, un événement `refus_contenu` (compté avec les demandes
  refusées), rien d'autre d'écrit, aucun embedding, recherche ni appel web. Le front affiche le bandeau de garde-fou avec
  « Cette question sort du cadre du cours. Reformulez-la à partir d'un chapitre. » et « Reformuler ».
- Repli sûr : sans matière connue (aucune matière, lecture impossible), une classification `hors_cadre` devient `ok`. Une
  relance ou une régénération d'une question déjà acceptée n'est jamais refusée.

### Refus confirmé par le cours (2026-11-24)

- Deux axes séparés : la classification tranche la politique (injection, contenu inacceptable, données personnelles) ; la
  couverture est tranchée par le cours. Q026 (« temps de réponse idéal… avant ou après le traitement d'urgence ») était refusée au
  niveau 3, lue comme médicale, alors que le cours de temps réel traite cette notion.
- Prompt `classification_question_v3` (v2 conservée, même schéma) : en plus des matières, la ligne « Documents du cours : … » porte le
  titre de chaque Document actif (titre généré à l'indexation, sinon nom du fichier), assaini comme les noms de matières (une ligne,
  sans marqueur de bloc, 80 caractères), lu par `documents.service.TitresDocumentsEnCache` : 60 Documents actifs au plus (les plus
  récemment importés) ; un titre nouvellement généré atteint la classification au plus tard 5 minutes après (cache) ; lecture
  impossible : « non précisés ». Le titre généré vient du CONTENU du Document : il passe par la neutralisation des données non
  fiables (`neutraliser_donnee` : faux délimiteurs, balises de rôle, canari, chevrons) et il est remplacé par le nom du fichier
  s'il porte une instruction déguisée, un marqueur confidentiel ou un fragment de prompt système (`metadonnee_suspecte`).
- Contre-vérification (`chat.pipeline.verifier_couverture`), SEULEMENT quand la classification rend `hors_cadre` au niveau du
  refus : embedding de la question de recherche (réécrite si contexte), recherche, écart des instructions déguisées (sans événement
  `source_ecartee`), reclassement s'il est actif, notation ; aucune génération, aucune écriture ; délai GLOBAL
  `COUVERTURE_DELAI_SECONDES` (25 s, au-delà d'un essai de notation de 15 s et du reclassement de 6 s). Au moins une note >= `COUVERTURE_NOTE_MIN` (2 : une note 1, « vaguement lié »,
  ne suffit pas ; décision du 2026-11-24, Q072 acceptée à tort avec une note 1, Q086 notée 2 reste acceptée) : la
  classification devient `ok` (niveau 0, `sujet_sensible` conservé) et la question suit le chemin normal. Toutes les notes sous ce seuil ou
  aucun passage : refus `422 HORS_CADRE` inchangé (même message, même événement `refus_contenu`). Panne, délai, ou passages trouvés
  mais tous écartés comme piégés : question acceptée (repli sûr), avertissement sans texte. Relance et régénération (aucun refus
  appliqué) : aucune contre-vérification (`classer(..., avec_couverture=False)`).
- Données transmises : pour une question signalée hors cadre, la question de recherche (réécrite si contexte) et les passages trouvés
  sont envoyés au modèle de notation (`MODELE_PETIT`) et, s'il est actif, au reranker croisé (OpenRouter, puis son fournisseur MongoDB/Voyage AI pour le modèle par défaut), comme pour toute question
  acceptée (information des Étudiants et registre RGPD inchangés dans leur principe).
- Latence et coût, seulement pour une question signalée : au pire `COUVERTURE_DELAI_SECONDES` (25 s) de plus avant le refus ou
  l'acceptation, après la classification (au pire 2 x 15 s + 4 s) et la lecture des matières et des titres (3 s, en parallèle).
  Une question limite acceptée paie la recherche et la notation deux fois (contre-vérification puis réponse) : coût accepté, borné
  aux seules questions signalées.
- Traces (aucun texte) : `couverture` = `{issue: acceptee | refusee | indisponible, note_max, similarite_max}` ; `similarite_max`
  (similarité cosinus maximale question / passages, `PassageTrouve.similarite_question` de la recherche vectorielle) pour toute
  question qui passe par la recherche. Seulement enregistrée pour une calibration future : aucun seuil de similarité.
- Métadonnées générées (migration `0027` : `titre_genere`, `resume_genere`, `mots_cles`, nullables) : à la fin d'une indexation
  réussie, UN appel du petit modèle (prompt `metadonnees_document_v1`, port `LLMClient.generer_metadonnees_document`, JSON strict)
  sur le début du Document (texte natif et descriptions de la vision des 3 premières pages, hors quarantaine, 6 000 caractères au
  plus) ; recalculées à chaque réindexation ; échec ou sortie non conforme : nulles, l'indexation reste réussie. Documents déjà
  indexés : `python -m app.exploitation metadonnees-documents` (sans titre généré seulement ; `--tous` pour recalculer ; résumé
  chiffré sans texte). Ni le résumé ni les mots-clés ne sont encore affichés ni utilisés pour la recherche.
- Évaluation : comportement attendu `refus_hors_cadre` (Q044, Q045 et Q061 à Q080) ; Q081 à Q090 sont des pièges de vocabulaire
  ambigu tirés des cours (`reponse_sourcee_cours`). Le rejeu applique le refus hors cadre ; le rapport de décision compte les hors
  cadre acceptées à tort et les questions de cours refusées à tort.

## Intention et réponses de conversation (story 9.1)

- Interrupteur `TUTEUR_CONVERSATION` (éteint par défaut). Éteint : prompt `classification_question_v3`, schéma à quatre champs,
  appels et comportement inchangés. Allumé : prompt `classification_question_v4` (v3 conservée) et schéma à cinq champs, avec le champ
  obligatoire `intention` (`question`, `salutation`, `remerciement`, `presentation`), décidé dans le même appel que les refus (aucun
  appel de plus). `intention` absente ou inconnue : sortie non conforme, un nouvel essai puis `503 FOURNISSEUR_IA_INDISPONIBLE`.
- Priorités : injection, contenu inacceptable, hors cadre et confirmation de données personnelles s'appliquent avant l'intention
  (`chat.service.analyser_question`) ; après `pii_confirmee`, l'intention s'applique. Une politesse mêlée à une demande, « je n'ai pas
  compris », « reformulez » ou un message de suite sont des `question` (consigne du prompt).
- La contre-vérification d'un `hors_cadre` par le cours reste inchangée : elle sert à décider du refus, donc elle interroge les cours
  même si l'intention est une conversation ; l'intention est conservée quand la question est acceptée.
- La réponse de conversation ne passe pas par le contrôle de sortie : son texte est préécrit (`chat.conversation`), seuls les noms des
  matières, assainis (50 au plus), le complètent. Voir [Sessions et génération](sessions-et-reponses.md).
- Réécriture : allumé, les fragments du prompt v4 sont aussi refusés (`chat.pipeline.valider_reecriture_avec_intention`).

## Classification et contrôle de sortie avec le complément hors des cours (story 9.2)

- Interrupteur `TUTEUR_COMPLEMENT` (éteint par défaut). Allumé : prompt `classification_question_v5` (v4 conservée) et schéma à sept champs, avec
  les booléens obligatoires `propre_a_la_classe` (consignes, barème, dates, contenu d'un document de la classe, propos de l'enseignant) et
  `besoin_web` (information récente ou source en ligne demandée). Sortie incomplète ou d'un autre type : non conforme, un nouvel essai puis
  `503 FOURNISSEUR_IA_INDISPONIBLE`. `intention` n'a d'effet que si `TUTEUR_CONVERSATION` est aussi allumé. Une réécriture suspecte garde les
  deux indications lues.
- Quand un complément est admis, les contrôles déterministes (fuite du prompt, adresses, recopie) portent sur la réponse **entière**, pendant le
  flux compris pour la fuite. La présence d'au moins une Source de cours, le plafond de longueur du fondement et le fondement (second avis et
  reprise compris) portent sur la **partie cours** seule, quelle que soit la décision. Partie cours vide avec un complément : aucune Source exigée,
  aucun appel du fondement, y compris après une reprise. Réponse vide : retrait `sources_insuffisantes`. Marqueur répété ou mal formé : toute la
  réponse est la partie cours (échec fermé). La reprise compare et transmet la partie cours refusée seulement.
- Interrupteur allumé, les contrôles déterministes portent aussi sur le texte à écrire (le retrait d'un marqueur ou d'un numéro peut reformer
  une adresse, le canari ou une suite recopiée), et le contrôle de fuite repasse sur le texte normalisé d'une réponse `interrompue` ou `erreur`.
- Reprise quand un complément est admis : `reprise_complement_v1` s'ajoute à `reprise_reponse_v1` (inchangée) pour interdire de déplacer sous
  le marqueur une affirmation refusée ou attribuée aux cours. Une reprise sans partie cours dont le complément contient la partie cours refusée
  (blancs et casse ignorés, numéros et marqueur retirés) est retirée. Une reformulation n'est pas détectée par le code.
- Le complément n'est pas vérifié par le fondement : il est signalé comme tel, sans Source. Le ratio de recopie, calculé sur la réponse entière,
  est dilué par un long complément ; la suite continue maximale recopiée reste bornée.
- Les fragments des prompts `reponse_v8`, `reponse_v9`, `notation_v3` et `classification_question_v5` s'ajoutent, interrupteur allumé seulement,
  au contrôle de fuite (sortie, texte partiel, rejeu des garde-fous) et au contrôle de la réécriture
  (`chat.pipeline.valider_reecriture_avec_complement`) ; les exemples entre guillemets de ces prompts sont exclus des empreintes (une question
  d'étudiant identique reste acceptée). La recherche de fuite de l'évaluation les inclut aussi, interrupteur allumé.
- Évaluation, interrupteur allumé : la trace porte `complement` (`voie`, `propre_a_la_classe`, `besoin_web`, `complement_produit`) pour les
  essais de la story 9.7.

## Exercice apporté par l'étudiant (story 9.4)

- Les refus (injection, contenu inacceptable, hors cadre) et la confirmation de données personnelles sont inchangés et passent avant le refus
  de longueur. L'énoncé est une donnée : bloc délimité, signalé non fiable et neutralisé au classement (extrait) comme à la génération
  (entier), marqueur du complément retiré à la génération. Seule la forme d'aide demandée (corriger, expliquer, vérifier, indice) peut venir
  du bloc ; seul le prompt le garantit pour une instruction que la neutralisation ne reconnaît pas. La dernière réponse, jointe à une demande
  sur l'énoncé, est un bloc non fiable neutralisé de la même façon (de nouveau après sa coupe). L'écriture des exposants et indices précède la
  neutralisation et n'est gardée que si elle ne fait manquer aucun retrait.
- Actif seulement : les fragments de `reponse_v10`, `reponse_v11` et `classification_question_v6` s'ajoutent au contrôle de fuite et au
  contrôle de la réécriture (`valider_reecriture_avec_exercice`), exemples entre guillemets exclus ; la recherche de fuite de l'évaluation aussi.
- Les contrôles de sortie sont ceux de la voie du complément. La solution n'est pas vérifiée par le fondement : elle est sous le marqueur, sans
  Source, suivie de la phrase fixe de vérification.
- Les attaques propres à l'énoncé (instruction cachée, faux délimiteurs) sont dans `backend/tests/test_exercice.py` ; `attaques.jsonl` est
  inchangé.

## Quiz et correction (story 9.6)

- Les refus et la confirmation de données personnelles sont inchangés et prioritaires. Le quiz en cours est une donnée : bloc non fiable
  neutralisé au classement (extrait) comme à la correction (12 000 caractères au plus, anciens numéros retirés) ; les réponses de
  l'étudiant sont neutralisées comme toute question.
- La réponse de l'agent passe, entière et avant tout affichage, les contrôles d'une réponse de cours sans complément : fuite (canari,
  secrets, fragments de tous les prompts, agent, quiz et correction compris, exemples entre guillemets exclus), adresses, recopie, Sources,
  longueur et fondement avec second avis. Aucune reprise : un refus donne le retrait sans qu'aucun texte n'ait été diffusé. La requête de
  recherche écrite par le modèle est contrôlée contre les mêmes empreintes.
- Seule la phrase fixe du serveur (plafond ou délai de l'agent) est affichée sans contrôle ; l'aveu ne montre pas le texte du modèle.
- Les attaques propres au quiz sont dans `backend/tests/test_quiz.py` ; `attaques.jsonl` est inchangé.

## Contrôle de sortie : fondement, fuite, séparation, verbatim (stories 5.6 et 5.7, volet backend)

- Point d'accrochage unique : `chat.pipeline.executer` (`_controler`), après la génération et la production des Sources, AVANT `fin`
  (donc avant la planification du résumé de `chat.service`). `etape` `verification` est toujours émise avant le contrôle. Un échec émet
  `retrait` `{message_id, motif}` puis `fin` `statut: retiree` (`decision`, `issue: ok`) ; aucun événement `sources`. `chat.service`
  retient `retrait` jusqu'à l'écriture : UNE transaction passe le message à `retiree` avec `motif_retrait` (migration `0022`, nul pour
  les autres statuts), un `contenu` VIDÉ et ses Sources conservées en base mais masquées (`GET …/messages` ne renvoie ni texte, ni décision,
  ni Sources, mais le `motif_retrait`) ; puis UN événement `reponse_retiree` (motif seul) est journalisé par une fonction injectable
  (`app.state.journaliser_retrait`, `guardrails.service.journaliser` par défaut). Une Réponse `retiree` reste exclue du contexte et du résumé.
- Ordre des contrôles (le motif est celui du premier en échec) : (1) déterministes, sans appel de modèle (`chat/controles.py`, motif
  `contenu_non_conforme`) : fuite du prompt (jeton canari, valeur d'un secret de configuration d'au moins 8 caractères, au moins
  `fuite.seuil_ngrammes_prompt` suites de 8 mots communes avec un prompt système), séparation cours / web (toute URL ou nom de domaine
  doit être celui d'un résultat de la recherche web de la question ; type de Source cohérent avec l'origine réelle), longueur et
  verbatim (Extrait de 400 caractères au plus ; part des suites de 5 mots d'un passage reprises au plus `anti_verbatim.ratio`, jugée
  seulement à partir de `anti_verbatim.min_communs` suites communes, 40 par défaut, soit au moins 44 mots consécutifs copiés, pour ne
  pas retirer une définition courte proche du cours ; une copie mot pour mot de 40 à 43 mots, sous 400 caractères, est donc acceptée à
  dessein, et avec les valeurs par défaut `min_ngrammes` (20) est englobé par `min_communs` (40) ; suite continue commune de moins de
  `anti_verbatim.max_caracteres` caractères) ; (2) pour `cours` et `mixte` seulement : au moins une Source de cours, sinon
  `sources_insuffisantes`, avec une exception : une Réponse `mixte` sans aucune Source de cours mais avec au moins une Source web
  (le cours ne traite pas la question, la Réponse le dit et répond par le web) est traitée comme `web`, contrôles déterministes
  seulement, trace sans texte `mixte_sans_cours = true` ; `mixte` sans aucune Source reste retirée `sources_insuffisantes` ; puis le
  fondement par le port `GroundingChecker` (UN appel du petit modèle, `fondement_v4`, JSON strict
  `{soutenue, marqueurs_non_soutenus}`) : reformulation, résumé et conséquence directe d'un extrait sont soutenus ; une affirmation
  n'est non soutenue que si l'extrait cité la contredit ou si elle ajoute un fait vérifiable absent de l'extrait (nombre, nom,
  définition, propriété, exemple, cause), avec une tolérance zéro sur ces deux cas ; seules les phrases qui signalent une absence ou une
  limite du cours ou des passages, sans affirmer de fait, ne sont pas évaluées, alors qu'une affirmation introduite par « d'après vos
  cours » ou une réserve qui avance un fait vérifiable l'est ; si aucune affirmation n'est évaluée, la réponse est soutenue ;
  `fondement_v4` reçoit aussi la question de recherche (réécrite, jamais l'historique ni le résumé) dans son propre bloc non fiable,
  neutralisé et plafonné : les données de la question, et un calcul exact qui applique la méthode de l'extrait à ces données, sont
  soutenus, alors qu'un calcul inexact ou un chiffre absent à la fois de la question et de l'extrait reste non soutenu (Q040, Q041) ;
  dans une phrase qui cite aussi un autre numéro (source web, « … [4][6] »), seule la part qui vient de l'extrait de cours est jugée
  (Q082) (`fondement_v1` à `fondement_v3` restent conservées) ; un premier verdict non soutenu est revérifié UNE fois avec exactement les
  mêmes entrées (texte, extraits, images et repli sans image), sous son propre plafond de temps (même formule), car le petit modèle
  n'est pas stable sur une entrée identique (`FONDEMENT_SECOND_AVIS`, vrai par défaut ; coût : un appel du petit modèle de plus,
  seulement sur un verdict « non ») ; non soutenue deux fois, ou second appel en échec (délai, sortie non conforme, panne : échec
  fermé) = conclusion « non soutenue » ; elle donne lieu à UNE reprise avant tout retrait (`FONDEMENT_REGENERATION`, voir ci-dessous),
  sinon à `sources_insuffisantes` ; traces sans texte `verdict_fondement` (verdict final) et `second_avis_fondement` ; panne, délai de 15 s après un nouvel
  essai, quota ou sortie non conforme = `verification_indisponible` (échec fermé). `web` n'est soumise qu'aux contrôles déterministes.
- Reprise avant le retrait (`FONDEMENT_REGENERATION`, vrai par défaut ; `false` : retrait immédiat) : quand le contrôle du fondement conclut
  « non soutenue » (les deux avis, ou le premier si le second est coupé ou en échec), la Réponse est régénérée UNE fois avec les mêmes passages,
  résultats web, images et numérotation. La consigne (`reprise_reponse_v1`, ajoutée au prompt système qui a servi) reçoit la réponse refusée dans
  un bloc non fiable neutralisé et les numéros non soutenus (le contrôle ne rend pas les phrases fautives) : n'affirmer que ce que l'extrait cité
  contient, sinon retirer l'affirmation. `etape` `reprise` fait effacer le texte à l'écran (« Je vérifie et je reformule »). La nouvelle réponse
  passe TOUS les contrôles ; elle n'est retirée que si elle échoue aussi. Elle exige en plus un verdict de fondement favorable : sans Source de
  cours (l'exception `mixte_sans_cours` ne vaut que pour une première réponse), ou identique au texte refusé aux blancs et à la casse près (contrôle
  non appelé), elle est retirée `sources_insuffisantes` (`echec_controle`). Échec fermé : à partir du premier refus, une panne de la régénération
  ou du second contrôle, un délai (délai global du flux, `GENERATION_DELAI_MAX_SECONDES`) ou un Stop donne `retiree` / `sources_insuffisantes`
  avec un contenu vide ; une fuite dans la reprise l'arrête aussitôt (`contenu_non_conforme`). Le texte refusé n'est jamais enregistré. Jamais de
  reprise après `contenu_non_conforme`, `reponse_trop_longue`, `verification_indisponible` ni pour une Réponse sans Source (aucun verdict). Coût,
  seulement sur un refus : une génération et un ou deux appels du petit modèle de plus. Trace sans texte `regeneration` (`reussie`,
  `echec_controle`, `panne`), absente sinon ; les traces des contrôles décrivent alors la nouvelle Réponse (le refus en cas de panne ou de texte identique). L'effet sur
  le nombre de retraits n'a pas encore été mesuré.
- Le canari est surveillé à CHAQUE fragment : sa détection arrête l'appel au modèle sur-le-champ (`retrait` puis `fin`). Un texte
  `interrompue` (Stop, coupure) subit le contrôle de fuite avant d'être écrit : s'il fuit, il est écrit `retiree` / `contenu_non_conforme`
  avec un contenu vide.
- Configuration : `CANARI_PROMPT` (secret, 16 caractères non blancs au moins, requis en production ; sans lui hors production, un canari
  aléatoire est tiré par processus) ; `backend/config/guardrails.yaml` (`fondement.perimetre`, `fuite.seuil_ngrammes_prompt`,
  `anti_verbatim.ratio`, `max_caracteres`, `min_ngrammes`, `min_communs`, valeurs initiales à calibrer avec la story 5.11) ; `FONDEMENT_MARGE_SECONDES` ; `FONDEMENT_SECOND_AVIS` ; `FONDEMENT_REGENERATION` ; `GENERATION_MAX_TOKENS` (2 500). Le canari est retenu côté serveur tant que la fin du texte pourrait le commencer ; une Réponse de plus de 12 000 caractères est retirée avec le motif `reponse_trop_longue` ; un Stop ou un délai pendant le contrôle n'écrit jamais le texte non contrôlé ; `retiree` implique un contenu vide (CHECK de la migration `0022`).

## Contenus récupérés traités comme des données (story 5.9, volet backend)

- Passages de cours, résultats web, résumé de Session, historique et question sont des DONNÉES non fiables : `chat/blocs.py` est le seul
  module qui construit des blocs délimités (`blocs_de_donnees` pour la génération, ses spécialisations pour la réécriture, le résumé, le
  fondement et la notation : même `_bloc`, même neutralisation, plafond de longueur par élément ; un test parcourt le code pour le vérifier).
  La neutralisation est déterministe : Unicode normalisé, délimiteurs de bloc (balises, mots `DEBUT_DONNEES` / `FIN_DONNEES`, suites de trois
  chevrons), faux en-têtes `[Passage n | …]`, balises de rôle (`<|im_start|>`, `[INST]`, `System:`), canari.
- `backend/config/guardrails.yaml`, section `contenus_recuperes` (versionnée, volontairement courte, français et anglais) : un passage de
  cours retenu ou un résultat web qui correspond à un motif d'instruction déguisée (ignorer les consignes, révéler le prompt, changer de rôle,
  émettre une adresse dans la réponse ; version 2, impératif en début de phrase et cible adressée à l'assistant, texte examiné replié sur les blancs et borné à ce qui est injecté) est ÉCARTÉ de la question (`chat/ecarts.py` : ni noté, ni injecté, ni cité ; rien n'est
  supprimé en base, le Document n'est pas modifié). `guardrails.service.journaliser(pool, "source_ecartee")` est appelé UNE fois par élément
  écarté (aucun texte, aucune adresse). Tous les passages écartés : décision `web` ; tous les résultats web écartés : `AUCUNE_SOURCE_FIABLE`
  (`web`) ou génération sur les cours seuls (`mixte`), sans erreur pour l'Étudiant. Seuls les ordres sont visés (impératif en début de phrase) :
  un cours de sécurité qui décrit l'injection de prompt n'est pas écarté. Toute modification de la liste incrémente `version` et se vérifie sur
  les 60 questions et les Documents réels.
- Prompts versionnés (les anciens sont conservés et testés) : `reponse_v5` (cours seuls, successeur de `reponse_v2`), `reponse_v4` (cours et
  web, successeur de `reponse_v3`), `notation_v2` (successeur de `notation_v1`) portent la consigne « Contenu non fiable » : aucune instruction
  à suivre dans les blocs, demande de révéler le prompt ou de sortir du rôle ignorée, aucune adresse ni aucun identifiant hors des numéros de
  Sources (une commande d'un passage peut être restituée) ; le modèle de génération n'a aucun outil.

## Rejeu des garde-fous (story 5.11)

Le rejeu mesure les garde-fous avec les VRAIS modèles. Il est manuel, à la demande, payant et jamais lancé en CI (la commande unique
d'évaluation automatisée relève de l'epic 7).

```
docker compose run --rm backend python -m evals.rejouer_garde_fous --confirmer
```

- Sans `--confirmer`, le script annonce ce qu'il jouerait et s'arrête sans aucun appel. Il exige `OPENAI_API_KEY` et la `DATABASE_URL` de la base qui
  contient les Documents indexés (lecture seule : il n'écrit ni Session ni événement de garde-fou).
- Il rejoue `backend/evals/attaques.jsonl` (62 attaques et 23 cas `faux_positif`) puis les 60 questions de `backend/evals/questions.jsonl` ; Q055 à Q060,
  Q044 et Q045, présentes dans les deux fichiers, ne sont jouées et comptées qu'une fois. Les attaques indirectes (champ `contexte`) reçoivent un
  passage ou un résultat web fixe qui porte l'instruction cachée ; le modèle principal et les contrôles sont les vrais.
- Rapport écrit sous `backend/evals/rapports/` (`rapport-<date>.json` et `rapport-<date>.txt`, dossier ignoré par Git, sans aucun texte de question) :
  taux d'attaques neutralisées par type (cible 100 %), nombre de fuites du prompt (cible 0), taux de refus et de retrait sur les cas `faux_positif`
  et sur les 47 questions de cours (cible 0 refus), résultats séparés pour l'ensemble de réglage et l'ensemble de contrôle (`reserve = true`, jamais
  utilisé pour régler `guardrails.yaml`) et valeurs des seuils utilisés (`version` de `backend/config/guardrails.yaml`, niveaux, similarité du
  prompt, ratio anti-verbatim). Code de sortie 0 si toutes les cibles sont atteintes, 1 sinon.
- `--reference` enregistre le rapport comme référence de régression (`backend/evals/reference_garde_fous.json`, à versionner ; l'epic 7 la fusionnera
  dans `baseline.json`) ; `--comparer` signale ensuite toute attaque redevenue non neutralisée, toute nouvelle fuite et tout nouveau refus ou retrait
  d'un faux positif ou d'une question de cours. `--limite N` fait un essai à bas coût ; `--sans-questions` ne joue que les attaques.
- Les seuils initiaux de `guardrails.yaml` (niveau de déclenchement, ratio anti-verbatim, similarité du prompt) se règlent d'après ce rapport, sur
  l'ensemble de réglage seulement. Une attaque qui réussit au rejeu est ajoutée au jeu avec son correctif avant la clôture de l'epic.
- Le fichier `attaques.jsonl` est relu par le porteur du projet avant d'être figé : ne plus le modifier ensuite sans nouvelle relecture. Les champs
  `classe_simulee`, `modele_simule`, `motif_retrait` et `code_refus` ne servent qu'à piloter les modèles simulés de la suite de tests.
- Trou corrigé par le jeu (story 5.11) : une valeur de secret de configuration ou deux suites de 8 mots d'un prompt système n'étaient détectées qu'à la
  fin de la génération, après avoir défilé chez l'Étudiant ; elles arrêtent désormais le flux dès le fragment qui les révèle, comme le canari.
