# Index de la documentation de Ragsco

Une ligne par document, avec son statut : **versionné** (dans le dépôt) ou **ignoré par Git** (local, jamais dans le dépôt). Le point d'entrée du projet est le [README du dépôt](../README.md).
Un test (`backend/tests/test_readme_documentation.py`) échoue si un fichier de `docs/` n'est pas dans cet index, si l'index cite un fichier absent, si un lien ou une commande du README ou de cet index est faux,
ou si un secret ou une adresse e-mail apparaît dans la documentation.

## Exploitation (`docs/exploitation/`)

Procédures du porteur du projet, vérifiées par des tests ; point d'entrée : le runbook.

| Document | Statut | Contenu |
|----------|--------|---------|
| [exploitation/runbook.md](exploitation/runbook.md) | versionné | Point d'entrée : quel document ouvrir selon la situation, et les tests qui gardent le runbook exact. |
| [exploitation/supabase-production.md](exploitation/supabase-production.md) | versionné | Création et réglage du projet Supabase de production : rôles, migrations, bucket, GitHub, rôle de lecture. |
| [exploitation/render-backend.md](exploitation/render-backend.md) | versionné | Déploiement du backend sur Render : variables, ordre de déploiement, veille et mise à jour. |
| [exploitation/frontend-vercel.md](exploitation/frontend-vercel.md) | versionné | Déploiement du frontend sur Vercel, OAuth App GitHub de production et premier administrateur. |
| [exploitation/variables.md](exploitation/variables.md) | versionné | Chaque variable d'environnement du backend (un test le garde à jour avec `core/config.py`). |
| [exploitation/ping.md](exploitation/ping.md) | versionné | Ping de 7 h à 22 h et alertes d'indisponibilité. |
| [exploitation/sauvegarde.md](exploitation/sauvegarde.md) | versionné | Sauvegarde quotidienne chiffrée, copiée hors de Supabase. |
| [exploitation/restauration.md](exploitation/restauration.md) | versionné | Test de restauration dans une base jetable, puis sur un projet vierge. |
| [exploitation/rotation-des-cles.md](exploitation/rotation-des-cles.md) | versionné | Rotation de chaque secret, effets et ordre des opérations. |
| [exploitation/couts.md](exploitation/couts.md) | versionné | Coûts par question, plafonds OpenAI et Tavily, alertes de dépense. |
| [exploitation/incidents.md](exploitation/incidents.md) | versionné | Une fiche par situation d'incident, pause Supabase, incidents de sécurité et notification. |
| [exploitation/plan-payant.md](exploitation/plan-payant.md) | versionné | Critères et actions pour passer à un plan payant. |
| [exploitation/premiere-semaine.md](exploitation/premiere-semaine.md) | versionné | Routine jour par jour de la première semaine d'ouverture progressive. |
| [exploitation/journal-exploitation.md](exploitation/journal-exploitation.md) | versionné | Journal des relevés, des exercices et des décisions de réexamen (sans donnée personnelle). |
| [exploitation/journal-incidents.md](exploitation/journal-incidents.md) | versionné | Registre interne des incidents et des violations de données (sans donnée personnelle). |
| [exploitation/journal-restauration.md](exploitation/journal-restauration.md) | versionné | Une ligne par test de restauration. |
| `docs/exploitation/journal-sauvegardes.md` | ignoré par Git | Journal local des sauvegardes, écrit par la commande de sauvegarde sur le poste du porteur (absent d'un clone neuf). |

## Lancement (`docs/lancement/`)

Pièces de la mise en production.

| Document | Statut | Contenu |
|----------|--------|---------|
| [lancement/preuves/](lancement/preuves/) | versionné | Résumés datés écrits par les commandes de vérification (sans valeur secrète ni adresse complète). |
| [lancement/import-production.md](lancement/import-production.md) | versionné | Import des documents réels par l'espace administrateur de production et contrôle de l'empreinte du corpus (P13). |

## Documentation technique (`docs/technique/`)

Référence du backend et du frontend, déplacée du README (texte des stories d'origine).

| Document | Statut | Contenu |
|----------|--------|---------|
| [technique/authentification-et-comptes.md](technique/authentification-et-comptes.md) | versionné | Jeton, session vérifiée, connexion GitHub, rôles, premier administrateur, suppression de compte. |
| [technique/indexation-des-documents.md](technique/indexation-des-documents.md) | versionné | Import, extraction, vision, quarantaine, reprise et veille de Render. |
| [technique/sessions-et-reponses.md](technique/sessions-et-reponses.md) | versionné | Sessions, flux de réponse, recherche, notation, citations, complément web, résumé, compteurs. |
| [technique/garde-fous.md](technique/garde-fous.md) | versionné | Classification, limites de débit, contrôle de sortie, contenus récupérés, rejeu des garde-fous. |
| [technique/outils-exploitation.md](technique/outils-exploitation.md) | versionné | Commandes `python -m app.exploitation` : diagnostic, vérification externe, sauvegarde, restauration, décisions d'exploitation. |
| [technique/frontend.md](technique/frontend.md) | versionné | Commandes npm, sécurité, connexion, coquille, documents et suivi d'indexation. |
| [technique/evaluation.md](technique/evaluation.md) | versionné | Jeu d'évaluation, métriques, juge, attaques, référence, latence, charge, dossier d'ouverture, pannes. |
| [technique/carte-ragsco.svg](technique/carte-ragsco.svg) | versionné | Source de la carte de l’architecture IA (image `carte-ragsco.png` à la racine, affichée en tête du README, à régénérer après toute modification) : ingestion, recherche, décision, génération, contrôles, évaluation. |

## Documentation de l'API (`backend/docs/api/`)

| Document | Statut | Contenu |
|----------|--------|---------|
| [../backend/docs/api/README.md](../backend/docs/api/README.md) | versionné | Présentation de la documentation de l'API et façon de la régénérer. |
| [../backend/docs/api/openapi.json](../backend/docs/api/openapi.json) | versionné | Schéma OpenAPI trié et stable (généré, comparé au code par un test). |
| [../backend/docs/api/sse.md](../backend/docs/api/sse.md) | versionné | Protocole du flux de réponse (événements et champs). |
| [../backend/docs/api/erreurs.md](../backend/docs/api/erreurs.md) | versionné | Table de tous les codes d'erreur (générée depuis le code). |
| [../backend/contrats/README.md](../backend/contrats/README.md) | versionné | Contrat JSON des événements SSE et façon de le régénérer. |

## Tests, évaluation et configuration

| Document | Statut | Contenu |
|----------|--------|---------|
| [../backend/tests/README.md](../backend/tests/README.md) | versionné | Suites de tests (isolation, garde-fous, pannes, suppression de compte) et matrice des pannes. |
| [../backend/evals/questions.jsonl](../backend/evals/questions.jsonl) | versionné | Jeu de questions de l'évaluation (vérité attendue relue par le porteur). |
| [../backend/evals/attaques.jsonl](../backend/evals/attaques.jsonl) | versionné | Jeu d'attaques des garde-fous (relu et figé). |
| [../backend/evals/evals.yaml](../backend/evals/evals.yaml) | versionné | Réglages de l'évaluation (plafond de coût, température, couverture). |
| [../backend/evals/tarifs.yaml](../backend/evals/tarifs.yaml) | versionné | Tarifs des modèles pour estimer le coût d'une évaluation. |
| [../backend/evals/seuils.yaml](../backend/evals/seuils.yaml) | versionné | Seuils absolus et relatifs de l'évaluation. |
| `backend/evals/rapports/` | ignoré par Git | Rapports d'évaluation et de charge (contiennent du texte de cours). |
| [../backend/config/guardrails.yaml](../backend/config/guardrails.yaml) | versionné | Réglages des garde-fous (catégories, seuils, motifs). |
| [../backend/config/exploitation.yaml](../backend/config/exploitation.yaml) | versionné | Seuils et attendus des commandes d'exploitation. |
| [../.env.example](../.env.example) | versionné | Modèle des variables du backend (sans valeur secrète). |
| [../frontend/.env.local.example](../frontend/.env.local.example) | versionné | Modèle des trois variables publiques du frontend. |
| `.env` | ignoré par Git | Variables locales du backend : ne jamais y mettre de secret ailleurs. |
| `backend/.env.production.local` | ignoré par Git | Configuration de production lue par `python -m app.exploitation configuration`. |
| `backend/.env.sauvegarde.local` | ignoré par Git | Configuration du poste de sauvegarde (destination, clé publique). |

## Planification et suivi du projet

| Document | Statut | Contenu |
|----------|--------|---------|
| [../A-FAIRE-PAR-YVON.md](../A-FAIRE-PAR-YVON.md) | ignoré par Git | Ce qui reste à faire de la part du porteur, par étape (notes locales). |
