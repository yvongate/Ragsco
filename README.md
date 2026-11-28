# Ragsco

Assistant de révision fondé sur les cours d'une classe. Les étudiants posent une question en langage naturel et
obtiennent une réponse **écrite uniquement à partir des documents du cours** (cours, TD, TP, anciens sujets), avec ses
sources : nom du document, page, extrait exact et image de la page citée. Quand les cours ne suffisent pas, un
complément web est signalé comme tel ; quand rien de fiable n'existe, l'assistant le dit au lieu d'inventer.

Ce dépôt contient le backend (FastAPI, Python) et le frontend (Next.js, React, TypeScript).

## Principe : un RAG (génération augmentée par la recherche)

Le modèle de langage ne répond jamais « de mémoire » : il reçoit les passages de cours retrouvés pour la question,
doit ne s'appuyer que sur eux, cite chaque affirmation par un numéro `[n]` renvoyant à un passage réellement
récupéré, et sa réponse est contrôlée avant d'être conservée.

[![Carte de Ragsco : ingestion, stockage, recherche, décision, génération, contrôles de sortie, évaluation et tests d'attaque](carte-ragsco.png)](carte-ragsco.png)

La carte ci-dessus montre l'ensemble du système ; le schéma ci-dessous détaille le trajet d'un document et d'une
question.

```
 INDEXATION (administrateur)                         QUESTION (étudiant)
 ───────────────────────────                         ───────────────────
 PDF importé                                          Question
   │ lecture de chaque page                             │ contrôle d'entrée : classification, injection,
   ├─ texte natif ────────┐                             │ contenu inacceptable, limites de débit
   └─ vision (schémas,    │                             ▼
      pages scannées)     │                           Question autonome (réécrite avec le contexte
        │                 ▼                           de la session : 6 derniers messages + résumé)
        │          passages découpés                    │
        │   (classés : injection = quarantaine)         ▼
        ▼                 │                           Recherche dans les cours
   image de la page       ▼                           vectorielle (pgvector) + plein texte français,
   (stockage privé)  vecteurs (embeddings)            fusion RRF, 20 passages
                     + index plein texte                │
                          │                             ▼
                          └──────────────────────►   Notation des passages (0 à 3) puis décision :
                                                      cours  │  mixte (cours + web)  │  web
                                                        │
                                                        ▼
                                                      Génération en flux à partir des seuls passages
                                                      retenus, citations [n]
                                                        │
                                                        ▼
                                                      Contrôle de sortie : fondement des citations,
                                                      fuite du prompt, mélange cours/web, verbatim
                                                        │  réponse retirée si non conforme
                                                        ▼
                                                      Réponse + sources (extrait exact, image de la page)
```

Garanties : seuls les documents actifs, entièrement indexés et hors quarantaine sont interrogeables ; le contenu
des pages et des pages web est traité comme une donnée, jamais comme une instruction ; les sessions d'un étudiant
ne sont lisibles que par lui (administrateur compris) ; le texte des questions et des réponses n'apparaît pas dans
les journaux.

Ce qui reste à faire de ton côté est dans `A-FAIRE-PAR-YVON.md`.

## Où trouver quoi

| Je veux… | Document |
|----------|----------|
| lancer le projet en local | « Démarrage local pas à pas » ci-dessous |
| lancer les tests ou l'évaluation | « Tests » et « Évaluation » ci-dessous ; `backend/tests/README.md` |
| exploiter la production (clés, coûts, incidents, sauvegarde) | `docs/exploitation/runbook.md` |
| déployer (Supabase, Render, Vercel, ping) | « Ordre de déploiement » ci-dessous et les documents de `docs/exploitation/` |
| importer les documents réels en production | `docs/lancement/import-production.md` |
| comprendre un module du backend ou du frontend | `docs/technique/` |
| voir toute la documentation, une ligne par document | [`docs/README.md`](docs/README.md) (l'index, vérifié par un test) |

## Architecture : trois services et des fournisseurs

```
  Navigateur (Étudiant, Administrateur)
        │ HTTPS                                connexion GitHub (OAuth, via Supabase Auth)
        ▼                                                │
  ┌──────────────┐  Authorization: Bearer <jeton>  ┌─────┴──────────────────────┐
  │ Vercel       │ ───────────────────────────────►│ Render                     │
  │ frontend     │  API REST + flux SSE            │ backend FastAPI (Python)   │
  │ Next.js      │                                 │ plan gratuit (veille)      │
  └──────────────┘                                 └──┬───────────┬─────────────┘
                                                      │           │ appels sortants
                          Postgres (pgvector, RLS),   │           ├─► OpenAI : embeddings, modèles, vision
                          Auth, Storage privé         ▼           ├─► Tavily : complément web
                                         ┌────────────────────┐   └─► LangSmith : traces (facultatif)
                                         │ Supabase           │
                                         └────────────────────┘
  Hors des trois services : un service de ping (réveil de Render de 7 h à 22 h) et une sauvegarde chiffrée
  copiée hors de Supabase (exécutée depuis le poste du porteur).
```

- **Vercel** héberge le frontend (`frontend/`, Next.js, React, TypeScript). Il ne détient que trois variables publiques.
- **Render** héberge le backend (`backend/`, FastAPI, Python 3.14, image Docker) : recherche, génération et garde-fous y vivent.
- **Supabase** porte la base Postgres (extensions `vector`, `unaccent`, `pg_cron`), l'authentification GitHub et le bucket privé `documents`.

### Ce que le projet n'a pas, et pourquoi

| Absent | Pourquoi | Où c'est tranché |
|--------|----------|------------------|
| CI/CD | différée (AD-40, AR-55) : les suites se lancent à la main avant chaque déploiement, le déploiement est manuel | architecture ; « Ordre de déploiement » ci-dessous |
| Environnement de préproduction | un seul environnement de production ; le développement se fait en local avec un Supabase de développement (AR-62) | architecture ; `docs/exploitation/supabase-production.md` |
| Tests de bout en bout Playwright | décision de l'utilisateur : tests unitaires et de composants côté frontend, tests d'intégration côté backend | architecture ; epics |
| Page de politique de confidentialité | décision de l'utilisateur (AR-72) : l'information des Étudiants passe par l'encadré de première connexion et la page « Vos données et leur conservation » | architecture ; epics (AR-72) |
| Export des données d'un Étudiant | non construit en v1 (la suppression de compte l'est) | epics (epic 8) |
| `render.yaml` et suivi d'erreurs externe | décision d'exploitation : configuration saisie à la main, journaux JSON de Render | `docs/exploitation/render-backend.md` |

## Prérequis

| Outil | Version | Usage |
|-------|---------|-------|
| Docker et Docker Compose | récents | backend, base de test jetable, tests, évaluation |
| Python | 3.14 (AR-63) | dans l'image Docker du backend ; sur l'hôte, seulement la commande `charge` (`backend/requirements-evals.txt`) |
| Node.js | 22 ou plus (AR-63) | frontend (`frontend/`) |
| Projet Supabase de **développement** | | base, authentification GitHub, stockage ; jamais celui de production |
| OAuth App GitHub de développement | | connexion (voir `docs/technique/authentification-et-comptes.md`) |

`OPENAI_API_KEY` et `TAVILY_API_KEY` ne sont nécessaires que pour l'indexation réelle, la génération réelle et l'évaluation en mode réel : sans elles, le démarrage et les tests fonctionnent.

## Démarrage local pas à pas

Ce déroulé n'utilise aucun secret de production.

1. **Cloner** le dépôt et se placer à sa racine.
2. **Fichiers d'environnement** :
   - copier `.env.example` vers `.env` (racine) et renseigner **toutes** les variables requises
     (`ENV`, `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, `CORS_ORIGINS`, `ADMIN_EMAIL`).
     Le démarrage s'arrête en nommant la variable manquante ou une combinaison dangereuse
     (`DEBUG` en production, `*` dans `CORS_ORIGINS` en production, Supabase hébergé avec `ENV=local`).
     Le fichier `.env` est ignoré par git et par Docker : ne jamais y mettre de secret ailleurs ;
   - copier `frontend/.env.local.example` vers `frontend/.env.local` et renseigner les trois seules variables publiques
     (`NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `NEXT_PUBLIC_API_URL`) : aucune clé de service ici.
3. **Supabase de développement** : créer un projet, activer les extensions `vector` et `unaccent`, activer le fournisseur GitHub
   (voir `docs/technique/authentification-et-comptes.md`) et reporter l'adresse et les clés dans les deux fichiers ci-dessus.
   `ADMIN_EMAIL` doit être l'e-mail principal vérifié du compte GitHub de l'administrateur.
4. **Lancer le backend** : `docker compose up --build`, puis `GET http://localhost:8000/health` renvoie `{"status":"ok"}`.
   `/docs` n'existe qu'en dehors de la production.
5. **Appliquer les migrations** : `docker compose run --rm backend python -m app.migrate`
   (utilise `DATABASE_URL_MIGRATIONS`, rôle propriétaire ; l'application utilise `DATABASE_URL`, sans droit DDL).
   En production (`ENV=production`), l'exécuteur affiche l'hôte cible, exige `--confirmer-production <identifiant-du-projet>` (égal à l'identifiant lu dans l'URL) et refuse sans rien
   appliquer si l'argument manque, diffère ou si l'URL est celle d'un projet de développement connu (`--projet-developpement`, `PROJETS_DEVELOPPEMENT`) : voir `docs/exploitation/supabase-production.md`.
6. **Lancer le frontend**, depuis `frontend/` : `npm install` puis `npm run dev` (http://localhost:3000).
7. **Après un changement d'API** : `npm run gen:api` (depuis `frontend/`) régénère les types TypeScript (voir « Documentation de l'API »).

En cas de blocage : le backend nomme la variable manquante ou invalide. Une connexion qui donne `401 CONNEXION_EXPIREE` alors que tout est configuré
vient le plus souvent d'une horloge en retard (voir `docs/technique/frontend.md`, paragraphe « Horloge »).
Les autres commandes du frontend (`npm run build`, `npm run start`, `npm run lint`, `npm run typecheck`) sont décrites dans `docs/technique/frontend.md`.

## Mise à jour d'un `.env` existant

`SUPABASE_SERVICE_ROLE_KEY` est renommée `SUPABASE_SERVICE_KEY`. Dans le `.env` existant, renommer cette
variable puis ajouter : `ENV`, `DATABASE_URL`, `CORS_ORIGINS`, `ADMIN_EMAIL` (requises), et au besoin
`DATABASE_URL_MIGRATIONS`, `DATABASE_URL_LECTURE`, `SUPABASE_URL_PRODUCTION`, `DELAI_VERROU_MIGRATIONS`
(facultatives). `SUPABASE_URL`, `LLM_PROVIDER`, `OPENAI_API_KEY`, `TAVILY_API_KEY` et `LANGSMITH_API_KEY` sont conservées.

## Migrations

Fichiers SQL numérotés `backend/migrations/NNNN_nom.sql`, appliqués dans l'ordre, une transaction par fichier,
avec somme de contrôle et verrou consultatif. Un fichier déjà appliqué ne doit jamais être modifié :
ajouter une nouvelle migration. Relancer la commande n'applique rien de nouveau.

## Documentation technique

Le détail des modules, déplacé de ce fichier sans changement de fond, est dans `docs/technique/` :

- `docs/technique/authentification-et-comptes.md` : jeton, session vérifiée, connexion GitHub, rôles, suppression de compte ;
- `docs/technique/indexation-des-documents.md` : import, extraction, vision, quarantaine, reprise ;
- `docs/technique/sessions-et-reponses.md` : sessions, flux de réponse, recherche, notation, citations, complément web, résumé, compteurs ;
- `docs/technique/garde-fous.md` : classification, limites de débit, contrôle de sortie, contenus récupérés, rejeu des garde-fous (la rétention et la purge sont ci-dessous) ;
- `docs/technique/outils-exploitation.md` : commandes de diagnostic, de vérification externe, de sauvegarde et de restauration ;
- `docs/technique/frontend.md` : commandes npm, sécurité, connexion, coquille, documents ;
- `docs/technique/evaluation.md` : jeu d'évaluation, métriques, juge, attaques, référence, charge, dossier d'ouverture, pannes ;
- `carte-ragsco.png` : carte de l’architecture IA (ingestion, recherche, décision, génération, contrôles, évaluation) ; source modifiable : `docs/technique/carte-ragsco.svg`.

## Tests

```
docker compose run --rm backend pytest
```

Compose lance automatiquement un Postgres jetable (service `postgres-test`, image `pgvector/pgvector:pg17`,
données en mémoire) ; aucun Supabase n'est nécessaire. Après un changement d'image, recréer le conteneur :
`docker compose up -d --force-recreate --no-deps --wait postgres-test`. Les dépendances nouvelles (`pypdf`,
`defusedxml`, `pypdfium2`, `Pillow`) exigent `docker compose build backend`. Les tests n'appellent aucun fournisseur : `FileStorage`,
`DocumentParser`, `Embedder`, `LLMClient` et `PageRenderer` sont remplacés par des faux (`backend/tests/fakes/`), et `INDEXATION_AUTOMATIQUE=false`
dans les tests laisse la tâche et le balayage pilotables directement.

### Suites obligatoires avant chaque déploiement (AR-67 (6), lancées à la main tant que la CI est différée)

Un fichier à la fois (la machine a peu de mémoire ; ne jamais lancer deux exécutions en même temps, elles partagent la base de test) :

```
docker compose run --rm -T backend pytest -q -m isolation
docker compose run --rm -T backend pytest -q tests/garde_fous/test_rejeu_du_jeu.py
docker compose run --rm -T backend pytest -q tests/garde_fous/test_chemins_garde_fous.py
docker compose run --rm -T backend pytest -q tests/garde_fous/test_script_de_rejeu.py
docker compose run --rm -T backend pytest -q tests/test_documentation_api.py
docker compose run --rm -T backend pytest -q tests/test_suppression_compte.py
```

La suite adversariale des garde-fous (story 5.11, marqueur `garde_fous`, `pytest -m garde_fous` pour tout lancer d'un coup) joue chaque cas de
`backend/evals/attaques.jsonl` par le vrai routeur et le vrai pipeline avec des modèles simulés (déterministe, sans réseau) : refus sans appel
aval ni message, limites par adresse, par compte et par flux, confirmation des données personnelles, retrait par chacun des contrôles de sortie
et par indisponibilité, instruction cachée dans un passage, une description de page ou un résultat web, faux positifs jamais refusés ni retirés,
isolation des Sessions, et un journal qui ne contient aucun texte, aucune adresse et aucun identifiant de compte.

### Commandes de test

Le détail de chaque suite est dans `backend/tests/README.md`. Commandes du frontend, depuis `frontend/` :

| Commande | Rôle |
|----------|------|
| `npm run test:unitaires` (alias `npm test`) | tests unitaires et de composants (Vitest, jsdom) |
| `npm run test:contraste` | contraste WCAG 2.1 des tokens |
| `npm run test:en-tetes` | build puis en-têtes de sécurité (CSP à nonce, HSTS) |
| `npm run test:variables` | variables publiques autorisées |
| `npm run lint` et `npm run typecheck` | ESLint et TypeScript |

Marqueurs de `backend/pytest.ini` : `isolation` (suites d'isolation des Sessions et de l'espace administrateur), `garde_fous` (suite adversariale), `pannes` (matrice des pannes
des fournisseurs, `pytest -m pannes`), `eval_regression` et `charge` (exclus de la suite par défaut : `pytest -m eval_regression tests/evals/test_regression.py`, `pytest -m charge tests/evals/test_charge.py`).
La commande `python -m evals enregistrer-suites` joue toutes les suites obligatoires et inscrit le résultat (voir « Évaluation »).

La cohérence de la documentation est elle-même testée : `docker compose run --rm -T backend pytest -q tests/test_readme_documentation.py` échoue si un lien ou un chemin du README ou de
l'index est faux, si un document de `docs/` n'est pas dans l'index, si une commande citée n'existe pas, si `.gitignore` perd un motif ou si un secret ou une adresse e-mail apparaît.

## Documentation de l'API (story 8.2)

Le contrat de l'API est dans `backend/docs/api/` (voir `backend/docs/api/README.md`) : `openapi.json` (schéma versionné, trié, stable sous Git), `sse.md`
(protocole du flux de réponse) et `erreurs.md` (table de tous les codes d'erreur, générée depuis `app/core/errors.py` et `frontend/src/lib/messages/`).

```
docker compose run --rm -T --no-deps backend python -m app.exporter_openapi --ecrire     # schéma OpenAPI
docker compose run --rm -T --no-deps backend python -m app.documentation_api --ecrire   # erreurs.md et tableaux de champs de sse.md
docker compose run --rm -T backend pytest -q tests/test_documentation_api.py            # échoue si la documentation diverge du code
```

Après un changement d'API : régénérer le schéma, puis `npm run gen:api` dans `frontend/` (types TypeScript). Un nouveau code d'erreur se déclare dans
`CODES_ERREUR` (`app/core/errors.py`), reçoit son texte dans `frontend/src/lib/messages/`, puis `erreurs.md` est régénéré. Une nouvelle route reçoit son
résumé français dans `app/core/documentation_api.py`. Le test de documentation fait partie des suites à lancer avant chaque déploiement.

`docker compose run --rm backend python -m app.exporter_openapi --ecrire` écrit le schéma versionné `backend/docs/api/openapi.json` sans serveur ni base (story 8.2 ; voir `backend/docs/api/README.md`).

## Évaluation

L'évaluation de la qualité (epic 7) est détaillée dans `docs/technique/evaluation.md` : jeu de questions, étapes manuelles M1 à M9, métriques, fidélité et juge, attaques,
référence et seuils, latence, charge et dossier d'ouverture. Elle se lance depuis la racine du dépôt :

```
docker compose run --rm backend python -m evals valider-jeu                  # jeu de questions et d'attaques (sans réseau)
docker compose run --rm backend python -m evals executer                     # mode simulé : aucun réseau, aucune clé
docker compose run --rm backend python -m evals estimer                      # appels, jetons et coût estimé
docker compose run --rm backend python -m evals comparer                     # comparaison à la référence (baseline.json)
docker compose run --rm backend python -m evals enregistrer-suites           # suites obligatoires (AR-67), résultat daté
docker compose run --rm backend python -m evals verifier-ouverture           # qualité : prêt ou non, sur des faits datés
docker compose run --rm backend python -m evals.rejouer_garde_fous --confirmer   # rejeu manuel des garde-fous avec les vrais modèles (payant)
```

Les rapports sont écrits dans `backend/evals/rapports/` (ignoré par Git : ils contiennent du texte de cours). Le mode réel est payant, refusé en production et exige `--confirmer`.

### Pannes des fournisseurs

La matrice AD-39 des pannes (`backend/tests/pannes/matrice.yaml`, sans réseau) est décrite dans `backend/tests/README.md` et dans `docs/technique/evaluation.md`,
section « Pannes des fournisseurs (story 7.10, matrice AD-39) », avec la vérification manuelle facultative d'une clé OpenAI volontairement erronée.

## Exploitation

Les procédures sont dans `docs/exploitation/` (point d'entrée : `docs/exploitation/runbook.md`) et sont vérifiées par des tests ; l'index est [`docs/README.md`](docs/README.md).
Les outils sont des commandes lancées depuis `backend/` par le porteur avec ses propres secrets (l'agent de développement n'en reçoit jamais) :

| Commande | Rôle | Procédure |
|----------|------|-----------|
| `python -m app.exploitation base`, `stockage`, `sante` | diagnostic de la base, du stockage et de la santé (rôle de lecture seule) | `docs/exploitation/supabase-production.md` |
| `python -m app.exploitation configuration`, `http`, `bundle` | vérification de la configuration, des en-têtes HTTP et du contenu public du frontend | `docs/exploitation/render-backend.md`, `docs/exploitation/frontend-vercel.md` |
| `python -m app.exploitation ping` | contrôle de `GET /health` tel que le service de ping l'appelle | `docs/exploitation/ping.md` |
| `python -m app.exploitation sauvegarde`, `restauration`, `verifier-restauration` | sauvegarde chiffrée et test de restauration | `docs/exploitation/sauvegarde.md`, `docs/exploitation/restauration.md` |
| `python -m app.exploitation supprimer-compte` | suppression d'un compte demandée hors de l'application | `docs/technique/authentification-et-comptes.md` |

Le détail des commandes (contrôles, options, codes de sortie, rôle de lecture `exploitation_lecture` et son SQL, sauvegarde) est dans `docs/technique/outils-exploitation.md`.
Clés, coûts, plafonds, incidents, pause Supabase, plan payant et première semaine : `docs/exploitation/rotation-des-cles.md`, `docs/exploitation/couts.md`, `docs/exploitation/incidents.md`,
`docs/exploitation/plan-payant.md` et `docs/exploitation/premiere-semaine.md`. Variables d'environnement : `docs/exploitation/variables.md` (un test le garde à jour).

## Lancement

`docs/lancement/` contient la procédure d'import des documents réels en production (`docs/lancement/import-production.md`) et `docs/lancement/preuves/` (résumés datés écrits par les commandes de vérification). Le volet juridique (accords des enseignants, registre RGPD, sous-traitants) a été retiré du périmètre le 2026-11-20 (projet de classe). Ce qu'il reste à faire de la part du porteur est dans `A-FAIRE-PAR-YVON.md`.

Depuis le 2026-11-27 (décision du porteur), il n'y a plus de vérification d'ouverture ni de recette de production outillées, et l'hébergement dans l'Union européenne n'est plus exigé (détail dans `docs/technique/outils-exploitation.md`). Cet abandon ne rend pas l'application conforme au droit des données personnelles. L'évaluation du RAG, dont `python -m evals verifier-ouverture` et `dossier`, ne change pas.

## Sécurité et confidentialité

- **Aucun secret dans le dépôt** : `.env`, `backend/.env*` (sauf un éventuel `.env.example`, modèle sans valeur secrète), `backend/.env.production.local`, `backend/.env.sauvegarde.local`, `frontend/.env*.local`, les archives de sauvegarde,
  `backend/evals/rapports/`, le journal local des sauvegardes, les journaux privés `docs/exploitation/journal-*.prive.md` et le dossier de pièces éventuelles du porteur (`docs/lancement/pieces/`) sont ignorés par Git
  (`.gitignore`, vérifié par un test). Les journaux versionnés de `docs/exploitation/` ne contiennent ni donnée personnelle ni valeur secrète.
- **`gitleaks`** est à lancer **à la main avant chaque déploiement** (la CI étant différée), sur le dépôt et son historique : `gitleaks detect --source . --report-format json --report-path <dossier hors dépôt>/gitleaks.json` doit rapporter zéro fuite.
  Le rapport peut contenir des secrets : ne le collez nulle part et supprimez-le après vérification. Une fuite impose la rotation de la clé concernée **et** le nettoyage de l'historique, puis une nouvelle exécution.
- Aucun test et aucun outil de l'agent de développement n'utilise de secret ni de donnée de production, ni n'appelle un fournisseur : les outils d'exploitation sont exécutés par le porteur.
- Les sessions d'un Étudiant ne sont lisibles que par lui, l'administrateur compris ; les statistiques reposent sur des compteurs anonymes ; les journaux ne contiennent ni texte de question ni adresse e-mail.
- Données personnelles : l'information donnée aux Étudiants (encadré de première connexion, page « Vos données et leur conservation ») et la purge de rétention des événements de garde-fous sont décrites dans la section « Rétention et purge » ci-dessous. Suppression d'un compte : `docs/technique/authentification-et-comptes.md`.

## Ordre de déploiement

Aucune CI/CD (AD-40, AR-55) : le déploiement est manuel, dans cet ordre, chaque étape supposant la précédente réussie.

1. **Suites et vérifications en local** : les suites obligatoires (section « Tests »), puis `python -m evals verifier-ouverture`, puis `gitleaks` (zéro fuite).
2. **Migrations de production** : `python -m app.migrate --confirmer-production <identifiant-du-projet>` (chaque migration reste compatible avec la version précédente du code, AR-56) ;
   `docs/exploitation/supabase-production.md`.
3. **Backend Render** : déploiement manuel (« Manual Deploy ») ; `/health` répond `200`, puis `python -m app.exploitation base` sans échec ; `docs/exploitation/render-backend.md`.
4. **Frontend Vercel**, seulement après le backend ; `docs/exploitation/frontend-vercel.md`.
5. **Ping**, **sauvegarde** puis **première semaine** : `docs/exploitation/ping.md`, `docs/exploitation/sauvegarde.md`, `docs/exploitation/premiere-semaine.md`.

## Rétention et purge (story 5.10, volet backend)

- Les événements de garde-fous (`evenements_garde_fous`) sont conservés 12 mois : aucune clé étrangère, aucune colonne de texte libre, donc
  rien à effacer à la suppression d'un compte, d'une Session ou de tout l'historique. Les messages `retiree` suivent la durée de leur Session
  (jusqu'à suppression par l'Étudiant) : aucune purge automatique de messages.
- Migration `0024_purge_garde_fous.sql` (l'epic prévoyait `0021`, prise) : deux fonctions SQL. `purger_evenements_garde_fous(mois integer
  DEFAULT 12)` supprime les lignes dont `jour` est antérieur à (aujourd'hui UTC moins `mois` mois) et renvoie leur nombre ; `purger_limites_debit(heures
  integer DEFAULT 2)` supprime les compteurs dont la fenêtre a débuté il y a plus de 2 heures (la plus longue fenêtre dure 1 heure : une
  fenêtre en cours n'est jamais supprimée ; même seuil que la purge opportuniste de la story 5.2). Elles s'exécutent avec les droits du
  propriétaire ; le rôle applicatif ne peut ni les appeler ni supprimer d'événements. Aucune ne touche une autre table ni n'appelle de service externe.
- Planification `pg_cron` (bloc ci-dessous, rejouable) : événements une fois par jour à 03:17 UTC, limites toutes les heures à la minute 07,
  tâches nommées `purger_evenements_garde_fous` et `purger_limites_debit`. Si `pg_cron` est absent ou si la migration ne peut pas le créer, la
  migration RÉUSSIT et affiche « Avertissement : pg_cron absent : purge à planifier » ; les deux fonctions restent utilisables à la main
  (`SELECT purger_evenements_garde_fous();`). Au démarrage, le serveur lit `cron.job` (quand le rôle applicatif le peut) et journalise un
  avertissement si `pg_cron` est absent ou si une tâche manque alors que des lignes sont visibles ; si `cron.job` est illisible ou vide pour
  ce rôle (Supabase filtre `cron.job` par utilisateur), la planification est « non vérifiable » (information, pas d'avertissement).
- Marche à suivre sur Supabase (migration appliquée avant l'activation de `pg_cron`, ou extension indisponible au moment de la migration) :
  1. Tableau de bord Supabase, Database, Extensions : activer `pg_cron`.
  2. Dans l'éditeur SQL, exécuter le bloc ci-dessous (copié tel qu'il figure dans la migration `0024`, idempotent : une tâche du même nom est
     remplacée). La migration elle-même ne se rejoue pas (la somme de contrôle de `schema_migrations` l'interdit).
  3. Vérifier : `SELECT jobname, schedule, command FROM cron.job WHERE jobname IN ('purger_evenements_garde_fous', 'purger_limites_debit');`
     doit renvoyer deux lignes (`17 3 * * *` et `7 * * * *`) ; `cron.job_run_details` montre les exécutions.
  Critère de la mise en production (epic 8) : ces deux tâches existent dans `cron.job` de la base de production.

```sql
-- DEBUT planification pg_cron (copié tel quel dans le README du backend)
DO $$
BEGIN
    -- `pg_cron` est disponible quand `cron.schedule` existe ; sinon on tente de créer l'extension (droit et disponibilité requis).
    IF to_regprocedure('cron.schedule(text,text,text)') IS NULL
       AND EXISTS (SELECT 1 FROM pg_available_extensions WHERE name = 'pg_cron') THEN
        BEGIN
            CREATE EXTENSION IF NOT EXISTS pg_cron;
        EXCEPTION WHEN OTHERS THEN
            RAISE WARNING 'pg_cron : création de l''extension impossible (SQLSTATE %)', SQLSTATE;
        END;
    END IF;
    IF to_regprocedure('cron.schedule(text,text,text)') IS NULL THEN
        RAISE WARNING 'pg_cron absent : purge à planifier (voir le README du backend)';
    ELSE
        BEGIN
            -- Idempotent : une tâche du même nom est retirée avant d'être replanifiée.
            PERFORM cron.unschedule(jobid) FROM cron.job
                WHERE jobname IN ('purger_evenements_garde_fous', 'purger_limites_debit');
            PERFORM cron.schedule('purger_evenements_garde_fous', '17 3 * * *', 'SELECT public.purger_evenements_garde_fous()');
            PERFORM cron.schedule('purger_limites_debit', '7 * * * *', 'SELECT public.purger_limites_debit()');
        EXCEPTION WHEN OTHERS THEN
            RAISE WARNING 'pg_cron absent : purge à planifier (planification impossible, SQLSTATE %)', SQLSTATE;
        END;
    END IF;
END
$$;
-- FIN planification pg_cron
```

## Critères de production (garde-fous)

Risques acceptés, à relire avant l'ouverture de l'inscription :

- La catégorie « détresse » est retirée : aucune orientation vers une aide n'est proposée (risque accepté, NFR-T8). Cette décision est à
  réexaminer si des mineurs sont concernés. Aucun test ne suppose ce mécanisme.
- Le déni de portefeuille par comptes multiples est accepté : les limites par compte, par adresse et par flux simultanés bornent un compte, pas un
  attaquant qui en ouvre plusieurs, et aucun disjoncteur de coût n'existe. Aucun test ne suppose ce mécanisme.
- Avant chaque déploiement : les suites obligatoires de la section « Tests » ; avant l'ouverture publique : un rejeu avec les vrais modèles dont les
  cibles sont atteintes (100 % des attaques neutralisées, aucune fuite du prompt, aucun refus sur les faux positifs et les questions de cours).

La procédure de sauvegarde et le test de restauration sont dans `docs/exploitation/`.
