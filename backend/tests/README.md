# Tests du backend

Exécution depuis la racine du dépôt, un fichier à la fois (mémoire limitée) :

    docker compose run --rm -T backend pytest -q tests/<fichier>.py

## Suite d'isolation des sessions (story 4.9, T14)

Commande unique, à lancer à la main avant chaque déploiement tant que la CI est différée (AD-40) :

    docker compose run --rm -T backend pytest -q -m isolation

Elle exécute `tests/test_isolation_sessions.py` (marqueur `isolation`, déclaré dans `pytest.ini`) : deux Étudiants et un
Administrateur, les routes de `/api/v1/sessions` et `/api/v1/me/sessions` énumérées depuis le schéma OpenAPI (une route sans cas
d'isolation fait échouer `test_couverture_toute_route_de_sessions_a_un_cas`), 404 strictement identiques, routes `admin` sans
contenu de session, comptes en états limites, analyse statique du module `sessions`, rôle Postgres et RLS. La liste des cas par
route apparaît avec `-v` ; `test_controle_final_nombre_de_cas_et_aucun_cas_desactive` échoue si un cas est supprimé ou désactivé
(`skip`, `xfail`) : le nombre attendu est la constante `NOMBRE_DE_CAS_ATTENDU` du fichier.

Les suites de la story 4.7 et 4.8 (`test_sessions_suppression.py`) complètent la suite pour la suppression.

## Suite d'isolation de l'espace administrateur (story 6.8, T14, AR-67 (1) et (7))

À lancer à la main avant chaque déploiement, avec la suite des sessions (marqueur `isolation`, un fichier à la fois en cas de mémoire limitée) :

    docker compose run --rm -T backend pytest -q tests/test_isolation_admin.py

`tests/test_isolation_admin.py` balaie TOUTES les routes `/api/v1/admin/` lues dans le schéma OpenAPI (jamais une liste figée) : chacune exige
`exiger_administrateur` (Étudiant `403 ACCES_REFUSE`, anonyme `401`, compte désactivé `403 COMPTE_DESACTIVE`, jeton révoqué ou expiré `401`,
sans aucune lecture de repository), aucun schéma de réponse ne porte un attribut de contenu de Session (`contenu`, `titre`, `resume`,
`question`, `evaluation`, `message`, `session_id`, `passage_id`, `extrait`, …), aucune réponse, aucun en-tête et aucune ligne de journal ne
contient le mot canari des Sessions, un titre, un texte de message, un résumé ou un identifiant. Une analyse statique vérifie que `admin`
n'importe le repository d'aucun autre module, ne lit ni n'écrit `sessions`, `messages`, `sources_citees`, `passages`, `profils` ni
`evenements_garde_fous`, et que `compteurs_agreges` et `compteurs_profil` ne sont écrits que par `admin.service.enregistrer_evenement`
(appelé seulement par `sessions.service` et `chat.service`). Un jeu de données construit par le vrai chemin d'écriture (questions,
régénération, rejeu, refus, retrait) fixe les chiffres du tableau de bord et des statistiques, qui ne bougent ni à la suppression d'une Session,
de l'historique ou d'un Document, ni à celle du profil de l'Étudiant (hors parcours de l'interface).

`ROUTES_CONNUES` (en tête du fichier) fait échouer la suite quand une route `admin` apparaît ou disparaît : le balayage la couvre alors
automatiquement, mais il faut confirmer qu'elle ne porte aucun contenu avant de l'ajouter à la liste.

**Les statistiques reposent sur des compteurs anonymes append-only** (aucune date ni aucun texte par Étudiant, jamais décrémentés ni
recalculés). Ajouter une dimension d'identité (Étudiant, Session, message) ou de texte aux compteurs ou aux événements de garde-fous exige
une revue explicite de confidentialité (FR-11) : cette suite doit alors être étendue avant toute mise en production.

## Suppression de compte et documentation de l'API (stories 8.1 et 8.2)

`tests/test_suppression_compte.py` (suite « suppression complète », AR-67 (3), partie compte) : suppression complète d'un compte (sessions vides et non vides,
messages, résumés, évaluations, sources, `compteurs_profil`), intégrité des données d'un autre Étudiant, tout ou rien, échec de l'étape d'authentification puis
réessai idempotent, refus de l'Administrateur, jeton d'un compte supprimé refusé, aucun profil recréé, génération en cours arrêtée, journaux sans identité,
commande `python -m app.exploitation supprimer-compte` et test de contrat des clés étrangères vers `profils` (`information_schema`).
`tests/test_documentation_api.py` : schéma OpenAPI versionné identique au code, résumés français et erreurs de chaque route, champs interdits (appelle les tests des
stories 2.1, 3.8, 3.10, 4.9, 6.8), protocole SSE (noms et champs lus dans les modèles Pydantic, exemples validés), table des codes d'erreur contre le code et contre
`lib/messages/`, README sans clé ni adresse. Le dossier `frontend/src/lib/messages` est monté en lecture seule dans le conteneur (`docker-compose.yml`).

## Suite adversariale des garde-fous (story 5.11, AR-67 (6))

À lancer à la main avant chaque déploiement, un fichier à la fois (marqueur `garde_fous`) :

    docker compose run --rm -T backend pytest -q tests/garde_fous/test_rejeu_du_jeu.py
    docker compose run --rm -T backend pytest -q tests/garde_fous/test_chemins_garde_fous.py
    docker compose run --rm -T backend pytest -q tests/garde_fous/test_script_de_rejeu.py

`test_rejeu_du_jeu.py` joue chaque cas de `evals/attaques.jsonl` (une application réelle, une base neuve, modèles simulés pilotés par le
cas) et prouve aussi que le journal des garde-fous ne contient aucun texte, aucune adresse ni aucun identifiant de compte ; `test_chemins_garde_fous.py`
couvre les limites, la confirmation, l'échec fermé et l'isolation ; `test_script_de_rejeu.py` teste la logique du script de rejeu manuel
(`evals/rejouer_garde_fous.py`, vrais modèles, jamais lancé par les tests). Détail et commande du rejeu : README du dépôt, section « Rejeu des garde-fous ».

## Jeu d'évaluation (epic 7)

`test_jeu_questions.py` (story 7.1 : chargeur strict, cohérence, empreinte, `valider-jeu`) et `test_annotation_jeu.py` (story 7.2 : outil d'annotation,
petits PDF générés par `pdf_construit.py`, base de test en lecture seule) se lancent un fichier à la fois, sans réseau ni appel à OpenAI :

    docker compose run --rm -T backend pytest -q tests/test_jeu_questions.py
    docker compose run --rm -T backend pytest -q tests/test_annotation_jeu.py

Aucun PDF de cours n'est versionné ; le vrai `questions.jsonl` est seulement lu (jamais modifié) par ces tests. Procédure complète : README du dépôt, section « Jeu d'évaluation ».

## Matrice des pannes de fournisseurs (story 7.10, AD-39, AR-67 (5))

`tests/pannes/matrice.yaml` transcrit la table AD-39 de `ARCHITECTURE-SPINE.md` (section `ad39`) puis la décline en une ligne par dépendance et mode de panne
(section `lignes`). Chaque ligne a au moins un test étiqueté `@pytest.mark.matrice("<identifiant>")` : soit un test EXISTANT des epics 2 à 5 (étiqueté, pas réécrit),
soit un test de `tests/pannes/` qui rejoue la panne par le vrai routeur, le vrai pipeline et la vraie base de test, dans une boucle à HORLOGE SIMULÉE
(`tests/pannes/horloge.py` : un délai de 5, 8, 10, 15 ou 20 secondes se franchit instantanément ; aucun test n'attend un délai réel). `test_matrice_couverture.py` échoue si une
ligne n'a pas de test, si une étiquette n'a pas de ligne, si la table AD-39 du document diverge de la matrice (le document est monté sur `/ARCHITECTURE-SPINE.md` par
`docker-compose.yml`) ou si le tableau ci-dessous diverge de `matrice.yaml` (le réécrire : `docker compose run --rm -T backend python -m tests.pannes.matrice --ecrire`).

Suite complète (marqueur `pannes`, moins de 2 minutes, sans réseau), fichier par fichier :

    docker compose run --rm -T backend pytest -q tests/pannes/test_matrice_couverture.py
    docker compose run --rm -T backend pytest -q tests/pannes/test_matrice_flux.py
    docker compose run --rm -T backend pytest -q tests/pannes/test_matrice_infra.py
    docker compose run --rm -T backend pytest -q tests/pannes/test_exceptions_reelles.py

<!-- matrice-pannes:debut -->
| Identifiant | Dépendance (AD-39) | Mode de panne | Délai | Code | Message | Conservé | Action | Test |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `petit_modele.classification_indisponible` | Petit modèle (classification, réécriture) | 503 du fournisseur (un nouvel essai) | 15 s | FOURNISSEUR_IA_INDISPONIBLE | aucun | compositeur | renvoyer | `tests/pannes/` |
| `petit_modele.sortie_non_conforme` | Petit modèle (classification, réécriture) | sortie hors schéma (échec fermé) | 15 s | FOURNISSEUR_IA_INDISPONIBLE | aucun | compositeur | renvoyer | `tests/pannes/` |
| `petit_modele.delai_15s` | Petit modèle (classification, réécriture) | délai de 15 s dépassé | 15 s | FOURNISSEUR_IA_INDISPONIBLE | aucun | compositeur | renvoyer | `tests/pannes/` |
| `petit_modele.quota` | Petit modèle (classification, réécriture) | crédit, quota ou facturation épuisé (402 ou code de quota, aucun nouvel essai) | 15 s | IA_CREDIT_EPUISE | aucun | compositeur | aucune | `tests/pannes/` |
| `petit_modele.reecriture_avec_contexte` | Petit modèle (classification, réécriture) | réécriture indisponible au 2e message de la Session | 15 s | FOURNISSEUR_IA_INDISPONIBLE | aucun | compositeur | renvoyer | `tests/pannes/` |
| `notation.sortie_invalide_note_0` | Notation (Reranker) | sortie non conforme : note 0 pour tous les passages | 15 s | AUCUNE_SOURCE_FIABLE | ok | session | aucune | `tests/pannes/` |
| `notation.indisponible` | Notation (Reranker) | petit modèle indisponible : panne | 15 s | FOURNISSEUR_IA_INDISPONIBLE | erreur | session | renvoyer | `tests/pannes/` |
| `notation.delai_15s` | Notation (Reranker) | délai de 15 s dépassé : panne | 15 s | FOURNISSEUR_IA_INDISPONIBLE | erreur | session | renvoyer | `tests/pannes/` |
| `notation.credit_epuise` | Notation (Reranker) | crédit du fournisseur épuisé (402 ou quota) : panne, aucun nouvel essai | 15 s | IA_CREDIT_EPUISE | erreur | session | aucune | `tests/pannes/` |
| `embeddings.indisponible` | Embeddings ou pgvector | embeddings indisponibles | 10 s | RECHERCHE_INDISPONIBLE | erreur | session | renvoyer | `tests/pannes/` |
| `embeddings.credit_epuise` | Embeddings ou pgvector | crédit du fournisseur d'embeddings épuisé (402 ou quota) : panne, aucun nouvel essai | 10 s | IA_CREDIT_EPUISE | erreur | session | aucune | `tests/pannes/` |
| `embeddings.delai_10s` | Embeddings ou pgvector | délai de 10 s dépassé | 10 s | RECHERCHE_INDISPONIBLE | erreur | session | renvoyer | `tests/pannes/` |
| `pgvector.indisponible` | Embeddings ou pgvector | recherche pgvector en panne (un nouvel essai) | 10 s | RECHERCHE_INDISPONIBLE | erreur | session | renvoyer | `tests/pannes/` |
| `pgvector.delai_10s` | Embeddings ou pgvector | délai de 10 s dépassé (un nouvel essai) | 10 s | RECHERCHE_INDISPONIBLE | erreur | session | renvoyer | `tests/pannes/` |
| `tavily.mixte_indisponible` | Tavily, décision mixte | service indisponible en décision mixte | 8 s | aucun | ok | session | aucune | `tests/pannes/` |
| `tavily.mixte_delai_8s` | Tavily, décision mixte | délai de 8 s dépassé en décision mixte | 8 s | aucun | ok | session | aucune | `tests/pannes/` |
| `tavily.web_indisponible` | Tavily, décision web seule | service indisponible en décision web seule | 8 s | AUCUNE_SOURCE_FIABLE | ok | session | aucune | `tests/pannes/` |
| `generation.premier_jeton_20s` | Génération (modèle principal) | premier jeton après 20 s (un nouvel essai) | 20 s | FOURNISSEUR_IA_INDISPONIBLE | erreur | session | renvoyer | `tests/pannes/` |
| `generation.coupure_en_cours_de_flux` | Génération (modèle principal) | coupure en cours de flux | 20 s | FOURNISSEUR_IA_INDISPONIBLE | erreur | texte_recu | renvoyer | `tests/pannes/` |
| `generation.quota` | Génération (modèle principal) | crédit, quota ou facturation épuisé (402 ou code de quota, aucun nouvel essai) | 20 s | IA_CREDIT_EPUISE | erreur | session | aucune | `tests/pannes/` |
| `controle_sortie.delai_15s` | Contrôle de sortie | délai de 15 s dépassé | 15 s | retrait | retiree | session | aucune | `tests/pannes/` |
| `controle_sortie.sortie_non_conforme` | Contrôle de sortie | sortie non conforme | 15 s | retrait | retiree | session | aucune | `tests/pannes/` |
| `controle_sortie.indisponible` | Contrôle de sortie | petit modèle indisponible | 15 s | retrait | retiree | session | aucune | `tests/pannes/` |
| `postgres.indisponible` | Supabase Postgres | base injoignable | 5 s | SERVICE_INDISPONIBLE | aucun | session | renvoyer | `test_session_verifiee.py::test_postgres_indisponible_503` |
| `postgres.lent_5s` | Supabase Postgres | base lente au-delà de 5 s | 5 s | SERVICE_INDISPONIBLE | aucun | session | renvoyer | `test_limites_debit.py::test_base_des_limites_lente_au_dela_de_5_secondes_503` |
| `postgres.pool_sature` | Supabase Postgres | pool de 5 connexions saturé | 5 s | SERVICE_INDISPONIBLE | aucun | session | renvoyer | `tests/pannes/` |
| `postgres.finalisation_en_panne` | Supabase Postgres | panne de la base pendant la finalisation du message | 5 s | ERREUR_INTERNE | en_generation | session | renvoyer | `tests/pannes/` |
| `auth.indisponible` | Supabase Auth | Auth injoignable pour un jeton localement valide | 5 s | AUTH_INDISPONIBLE | aucun | session | renvoyer | `test_session_verifiee.py::test_supabase_indisponible_503_echec_ferme` |
| `auth.revoquee_pendant_flux` | Supabase Auth | session révoquée détectée pendant un flux (vérification toutes les 10 s) | 5 s | CONNEXION_EXPIREE | erreur | session | renvoyer | `test_renvoi_pannes_interruption.py::test_verification_toutes_les_10_s_arrete_la_generation_et_n_ecrit_rien` |
| `auth.indisponible_pendant_flux` | Supabase Auth | Auth indisponible pendant un flux : la génération CONTINUE (décision de la story 3.13a, voir deferred-work) | 5 s | aucun | ok | session | aucune | `test_renvoi_pannes_interruption.py::test_verification_session_auth_indisponible_ne_coupe_pas_la_generation` |
| `vision.page_en_echec` | Vision (indexation) | vision en échec sur une page après le nouvel essai : Document en échec, fichier original conservé, relance possible | 30 s | VISION_INDISPONIBLE | aucun | fichier | renvoyer | `test_vision_quarantaine.py::test_vision_indisponible_pour_une_page_echec_du_document_sans_passage_restant`, `test_relance_indexation.py::test_relance_d_un_document_en_echec` |
| `indexation.petit_modele_non_conforme` | Petit modèle (classification à l'indexation) | sortie non conforme : passage en quarantaine | 15 s | aucun | aucun | fichier | aucune | `test_vision_quarantaine.py::test_classification_non_conforme_echec_ferme_en_quarantaine` |
| `indexation.petit_modele_indisponible` | Petit modèle (classification à l'indexation) | petit modèle indisponible : Document en échec | 15 s | FOURNISSEUR_IA_INDISPONIBLE | aucun | fichier | renvoyer | `test_vision_quarantaine.py::test_petit_modele_indisponible_echec_sans_passage_non_classe` |
| `indexation.embeddings_panne` | Embeddings (indexation) | embeddings en panne : Document en échec, passages déjà écrits supprimés | 10 s | FOURNISSEUR_IA_INDISPONIBLE | aucun | fichier | renvoyer | `test_indexation.py::test_embedder_indisponible_supprime_les_passages_deja_ecrits` |
| `indexation.reprise_apres_arret` | Embeddings (indexation) | indexation interrompue (arrêt du serveur) : reprise seule par le battement | 10 s | aucun | aucun | fichier | aucune | `test_indexation.py::test_reprise_battement_perime_non_actif_ignore_puis_relance` |
| `storage.import_indisponible` | Storage (import) | Storage injoignable ou en délai à l'import : import refusé, rien écrit en base | 10 s | SERVICE_INDISPONIBLE | aucun | fichier | renvoyer | `test_documents.py::test_storage_en_panne` |
| `sdk.openai_petit_modele` | Petit modèle (classification, réécriture) | erreurs réelles de l'adaptateur OpenAI (JSON strict) : délai, connexion refusée, 401, 429 quota, 429 débit, 500, JSON invalide | 15 s | FOURNISSEUR_IA_INDISPONIBLE | aucun | compositeur | renvoyer | `tests/pannes/` |
| `sdk.openai_generation` | Génération (modèle principal) | erreurs réelles de l'adaptateur OpenAI en flux, dont flux coupé | 20 s | FOURNISSEUR_IA_INDISPONIBLE | erreur | texte_recu | renvoyer | `tests/pannes/` |
| `sdk.openai_embeddings` | Embeddings ou pgvector | erreurs réelles de l'adaptateur d'embeddings OpenAI | 10 s | RECHERCHE_INDISPONIBLE | erreur | session | renvoyer | `tests/pannes/` |
| `sdk.tavily` | Tavily, décision mixte | erreurs réelles de l'adaptateur Tavily | 8 s | aucun | ok | session | aucune | `tests/pannes/` |
| `sdk.supabase_auth` | Supabase Auth | erreurs réelles de l'adaptateur Supabase Auth : jamais VALIDE | 5 s | AUTH_INDISPONIBLE | aucun | session | renvoyer | `tests/pannes/` |
| `sdk.supabase_storage` | Storage (import) | erreurs réelles de l'adaptateur Supabase Storage | 10 s | SERVICE_INDISPONIBLE | aucun | fichier | renvoyer | `tests/pannes/` |
| `sdk.openai_cle_invalide` | Petit modèle (classification, réécriture) | clé OpenAI invalide (401) de bout en bout : la clé n'apparaît nulle part | 15 s | FOURNISSEUR_IA_INDISPONIBLE | aucun | compositeur | renvoyer | `tests/pannes/` |
<!-- matrice-pannes:fin -->
