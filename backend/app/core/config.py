"""Configuration de l'application : lecture stricte des variables d'environnement.

Le démarrage est refusé si une variable requise manque ou si la combinaison
de valeurs est dangereuse. Les messages nomment la variable, jamais sa valeur.
"""

import os
import sys
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# Racine du dépôt, calculée depuis ce fichier (indépendante du dossier courant) ;
# dans le conteneur le fichier est absent, ce qui est toléré.
FICHIER_ENV = Path(__file__).resolve().parents[3] / ".env"


URL_OPENAI = "https://api.openai.com/v1"
URL_GROQ = "https://api.groq.com/openai/v1"
URL_OPENROUTER = "https://openrouter.ai/api/v1"
MODELE_RERANKER_DEFAUT = "mongodb/rerank-2.5-lite"  # payant, environ 0,012 centime par question (une mesure, 2026-11-24)
VALEURS_RERANKER_DESACTIVE = frozenset({"aucun", "off", "desactive", "désactivé", "none"})  # `RERANKER_MODELE=aucun`


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=FICHIER_ENV,
        env_file_encoding="utf-8",
        extra="ignore",
        # Une variable laissée vide (comme dans .env.example) équivaut à une variable absente.
        env_ignore_empty=True,
    )

    # Requises
    env: Literal["local", "test", "test_charge", "production"]  # `test_charge` : scénario de charge de la story 7.11 (`app.charge`, adaptateurs simulés)
    database_url: str
    supabase_url: str
    supabase_service_key: str
    cors_origins: str
    admin_email: str

    # Facultatives
    debug: bool = False
    database_url_migrations: str | None = None
    database_url_lecture: str | None = None
    supabase_url_production: str | None = None
    # Fournisseur des modèles de langage : absent ou `openai` (défaut) ; `openrouter` (accepté en production depuis la levée de
    # l'exigence de non-entraînement d'AR-69, le 2026-11-24) ; `groq` pour essayer un accès sans clé OpenAI (développement seulement,
    # refusé en production). Groq ne fournit pas d'embeddings : l'embedder reste celui d'OpenAI. Avec `openrouter`, les embeddings
    # passent aussi par OpenRouter (modèle `openai/text-embedding-3-small`), sauf `EMBEDDING_PROVIDER=openai`.
    llm_provider: Literal["openai", "groq", "openrouter"] | None = None
    embedding_provider: Literal["openai", "openrouter"] | None = None
    openai_api_key: str | None = None
    groq_api_key: str | None = Field(default=None, validation_alias=AliasChoices("GROQ_API_KEY", "GROQ"))
    openrouter_api_key: str | None = Field(default=None, validation_alias=AliasChoices("OPENROUTER_API_KEY", "OPENROUTER"))
    tavily_api_key: str | None = None
    langsmith_api_key: str | None = None
    # Sel du hachage des adresses IP ; requis en production (un sel local fixe sert ailleurs).
    ip_sel: str | None = None
    # Jeton canari du prompt système (story 5.7, secret) : chaîne aléatoire de 16 caractères non blancs au moins, insérée dans le
    # prompt de génération ; sa présence dans une Réponse la fait retirer. Requis en production (voir `app.prompts.canari`).
    canari_prompt: str | None = None
    # Rang, en partant de la droite, de l'adresse lue dans X-Forwarded-For : 1 = dernière entrée,
    # ajoutée par le proxy de confiance. 0 = aucun proxy de confiance, l'en-tête est ignoré.
    proxy_rang_ip: int = Field(default=1, ge=0, le=10)
    # Durée de vie du cache des clés publiques (JWKS) de Supabase.
    jwks_ttl_secondes: int = Field(default=600, ge=1)
    # Import de documents : taille maximale d'un fichier (25 Mo = 25 x 1 024 x 1 024 octets) et bucket privé.
    taille_max_fichier_octets: int = Field(default=25 * 1024 * 1024, ge=1)
    bucket_documents: str = "documents"
    # Formats acceptés : PDF seulement en v1 (`documents.format` est limité à `pdf`) ; Word et PowerPoint
    # sont refusés avec un message de conversion (story 2.6). Toute autre valeur est refusée au démarrage.
    formats_autorises: str = "pdf"
    # Inspection d'archive (story 2.6), répertoire central seulement : entrées, ratio annoncé, taille annoncée.
    archive_entrees_max: int = Field(default=5000, ge=1)
    archive_ratio_max: int = Field(default=100, ge=1)
    archive_taille_decompressee_max_octets: int = Field(default=200 * 1024 * 1024, ge=1)
    # Indexation (story 2.3). Le nom du modèle d'embeddings ne figure qu'ici (jamais dans le code).
    indexation_automatique: bool = True  # False : ni reprise, ni balayage, ni lancement après l'import
    embedding_modele: str = "text-embedding-3-small"
    embedding_dimension: int = 1536  # exactement 1536 : colonne vector(1536) (voir le validateur)
    embedding_url_base: str = "https://api.openai.com/v1"
    embedding_delai_secondes: float = Field(default=10.0, gt=0)
    embedding_lot_taille: int = Field(default=64, ge=1, le=256)  # passages vectorisés par appel
    passage_taille_jetons: int = Field(default=500, ge=2)
    passage_recouvrement_jetons: int = Field(default=50, ge=0)
    passage_longueur_max_caracteres: int = Field(default=6000, ge=100)
    indexation_tentatives_max: int = Field(default=3, ge=1)  # prises avant échec définitif (reprises)
    indexation_pages_max: int = Field(default=300, ge=1)
    indexation_delai_base_secondes: float = Field(default=20 * 60, gt=0)
    # 60 s par page (la story 2.3 prévoyait 10 s pour le seul texte) : vision et classifications sont séquentielles.
    indexation_delai_par_page_secondes: float = Field(default=60.0, ge=0)
    indexation_battement_secondes: float = Field(default=30.0, gt=0)
    indexation_battement_perime_secondes: float = Field(default=5 * 60, gt=0)
    indexation_balayage_secondes: float = Field(default=60.0, gt=0)
    # Vision et classification (story 2.5). Les noms de modèles ne figurent qu'ici (jamais dans le code) ;
    # valeurs par défaut à valider avec les vraies clés (voir deferred-work.md).
    modele_vision: str = "gpt-4.1-mini"
    modele_petit: str = "gpt-4.1-nano"
    llm_url_base: str = URL_OPENAI
    llm_delai_vision_secondes: float = Field(default=30.0, gt=0)
    # Température du petit modèle (notation, contrôle du fondement, classification, résumé) : 0 pour des verdicts stables.
    llm_temperature_petit: float = Field(default=0.0, ge=0, le=2)
    llm_delai_petit_secondes: float = Field(default=15.0, gt=0)
    llm_description_max_caracteres: int = Field(default=4000, ge=100)  # borne de la description d'une page
    # Image de page conservée en privé : grand côté en pixels (1 400 par défaut) et qualité WebP.
    page_image_grand_cote_px: int = Field(default=1400, ge=200, le=4000)
    page_image_qualite_webp: int = Field(default=80, ge=1, le=100)
    # Flux SSE des réponses (story 3.1) : commentaire de maintien de connexion toutes les 10 s (réglable pour les tests).
    sse_maintien_secondes: float = Field(default=10.0, gt=0)
    # Délai maximal d'une génération ; un message `en_generation` plus ancien (délai + 60 s de marge) est reclassé
    # `erreur` au démarrage puis par un balayage périodique (seulement si INDEXATION_AUTOMATIQUE : tâches de fond).
    generation_delai_max_secondes: float = Field(default=300.0, gt=0)
    balayage_generations_secondes: float = Field(default=60.0, gt=0)
    # Story 3.13 : un message `en_generation` plus ancien que ce délai (5 minutes) est reclassé `erreur` au début d'un
    # `GET …/messages` et d'un `POST …/messages` de la Session ; vérification périodique du flux (compte, Session, session
    # d'authentification : AR-31) toutes les `flux_verification_secondes` (10 s).
    # Défaut (`None`) : `generation_delai_max_secondes` + 60 s ; une valeur explicite doit dépasser le délai maximal d'au moins 30 s
    # (une génération vivante n'est jamais reclassée). Même valeur pour le balayage périodique.
    generation_orpheline_secondes: float | None = Field(default=None, gt=0)
    flux_verification_secondes: float = Field(default=10.0, gt=0)
    corps_question_max_octets: int = Field(default=64 * 1024, ge=1024)  # Content-Length des routes de question
    # Recherche et génération des réponses (story 3.2). Les noms de modèles ne figurent qu'ici ; valeur par défaut
    # de MODELE_PRINCIPAL à valider avec les vraies clés (voir deferred-work.md).
    modele_principal: str = "gpt-4.1"
    # Story 7.7 : modèle JUGE de l'évaluation (clé distincte, OpenAI seulement, jamais utilisé par le produit) ; `evals.yaml` (`modele_juge`) a la
    # priorité. Vide : pas de juge (l'évaluation réelle n'en exige alors ni tarif ni appel) ; à renseigner avec le tarif du modèle (étape M5).
    modele_juge: str = ""
    llm_delai_inactivite_flux_secondes: float = Field(default=30.0, gt=0)  # silence toléré entre deux fragments
    recherche_candidats: int = Field(default=50, ge=1)  # candidats par requête (vectorielle, plein texte)
    recherche_passages_max: int = Field(default=20, ge=1)  # passages renvoyés par la fusion RRF
    rrf_constante: int = Field(default=60, ge=1)
    hnsw_ef_search_repli: int = Field(default=200, ge=1, le=1000)  # sans scans itératifs (vector < 0.8)
    passages_retenus: int = Field(default=5, ge=1)  # passages retenus après la notation (story 3.7), notes > 0
    # Sélection MMR des passages retenus : poids de la note face à la diversité (similarité cosinus, même page = identique) pour
    # ordonner les candidats À L'INTÉRIEUR de chaque phase (les phases sont fixes) ; 1 = ordre d'avant inchangé. Hors [0, 1] : démarrage refusé.
    mmr_lambda: float = Field(default=0.7, ge=0, le=1)
    # Vision au moment de la réponse : images des pages dont le passage `visuel` est retenu, jointes à la génération et au
    # contrôle du fondement (au plus N, une par page) ; 0 désactive (prompts et appels d'avant).
    reponse_images_max: int = Field(default=3, ge=0, le=5)
    passage_prompt_longueur_max_caracteres: int = Field(default=2000, ge=100)  # plafond par passage injecté
    recherche_delai_secondes: float = Field(default=10.0, gt=0)  # Embedder et pgvector, un nouvel essai
    premier_jeton_delai_secondes: float = Field(default=20.0, gt=0)  # modèle principal, un nouvel essai
    # Contexte de Session et réécriture de la question (story 3.6) : messages `ok` du contexte, plafond par message
    # injecté dans les prompts ; le délai du petit modèle est `llm_delai_petit_secondes` (15 s, un nouvel essai).
    contexte_messages_nombre: int = Field(default=6, ge=1, le=20)
    contexte_message_plafond_caracteres: int = Field(default=1500, ge=100)
    # Plafond global de la réécriture = 2 x `llm_delai_petit_secondes` + cette marge (Retry-After borné à 2 s de
    # l'adaptateur + 2 s) : le pire cas de l'adaptateur (deux essais) n'est jamais coupé.
    reecriture_marge_secondes: float = Field(default=4.0, ge=0)
    # Limites de débit (story 5.2, AD-6 : aucun quota quotidien, AD-28 : aucun disjoncteur de coût). Fenêtre fixe d'une minute :
    # `LIMITE_IP_PAR_MINUTE` requêtes par IP (adresse du seul proxy de confiance, hachée avec un sel ; `/health` exclu) et
    # `LIMITE_QUESTIONS_PAR_MINUTE` questions (envois et régénérations) par compte ; au plus `FLUX_SIMULTANES_MAX` générations
    # en cours par compte (refus avec `Retry-After` de `FLUX_SIMULTANES_RETRY_AFTER_SECONDES`). `LIMITE_IP_ACTIVE=false` coupe
    # le compteur par IP : réservé aux tests et au développement local, jamais en production.
    limite_ip_active: bool = True
    limite_ip_par_minute: int = Field(default=300, ge=1)
    limite_questions_par_minute: int = Field(default=10, ge=1)
    # Statistiques d'usage (story 6.5) : nombre de jours de données (depuis le premier jour comptabilisé) en dessous duquel les séries
    # et classements sont renvoyés vides avec `donnees_suffisantes = false` (le client affiche « Pas assez de données… »).
    statistiques_min_jours: int = Field(default=2, ge=1, le=30)
    flux_simultanes_max: int = Field(default=2, ge=1)
    flux_simultanes_retry_after_secondes: int = Field(default=10, ge=1)
    # Notation des passages (story 3.7) : un seul appel du petit modèle (`llm_delai_petit_secondes`, un nouvel essai) ;
    # plafond global = 2 x ce délai + cette marge (Retry-After borné + marge). Plafond de caractères par passage
    # injecté dans le prompt de notation (valeur provisoire, à ajuster avec les vraies clés).
    notation_marge_secondes: float = Field(default=4.0, ge=0)
    # Contrôle du fondement des citations (story 5.6) : un appel du petit modèle (`llm_delai_petit_secondes`, un nouvel essai) ;
    # plafond PAR AVIS = 2 x ce délai + cette marge (au pire deux plafonds de suite quand le second avis est demandé).
    fondement_marge_secondes: float = Field(default=4.0, ge=0)
    # Second avis du contrôle du fondement : un verdict « non soutenue » est revérifié UNE fois avec les mêmes entrées (propre
    # plafond de temps, même formule) ; la Réponse n'est retirée que si le second verdict est aussi « non soutenue ». Coût : un appel
    # du petit modèle de plus, seulement sur un premier verdict « non ». `false` : un seul appel (comportement d'avant).
    fondement_second_avis: bool = True
    # Reprise après un refus : une Réponse jugée « non soutenue » (second avis compris) est régénérée UNE fois en signalant les
    # numéros non soutenus, puis repasse tous les contrôles ; retirée seulement si la nouvelle échoue aussi. Coût : une génération
    # et un ou deux appels du petit modèle de plus, seulement sur un refus. `false` : retrait immédiat (comportement d'avant).
    fondement_regeneration: bool = True
    # Borne de la génération en tokens du fournisseur (`max_tokens`) : environ 4 caractères par token en français, donc 2 500 reste
    # sous la limite de 12 000 caractères du contrôle du fondement ; une génération qui l'atteint est coupée (erreur de fournisseur).
    generation_max_tokens: int = Field(default=2500, ge=100)
    notation_passage_plafond_caracteres: int = Field(default=2000, ge=100)  # = plafond de génération : un passage (500 jetons) est lu en entier (2026-11-25)
    # Reranker croisé (cross-encoder) entre la recherche et la notation, ACTIF PAR DÉFAUT (décision du 2026-11-24) dès qu'une clé
    # `OPENROUTER_API_KEY` est présente (`reranker_actif`) : route `POST {RERANKER_URL_BASE}/rerank` d'OpenRouter ; garde
    # `RERANKER_GARDES` passages (entre PASSAGES_RETENUS et RECHERCHE_PASSAGES_MAX) pour la notation ; un appel sans nouvel essai
    # sous `RERANKER_DELAI_SECONDES`. Panne : ordre RRF. Sans clé : inactif (jamais de refus). `RERANKER_MODELE=aucun` le
    # désactive ; vide = défaut (`mongodb/rerank-2.5-lite`, routé par OpenRouter vers son fournisseur MongoDB/Voyage AI : payant,
    # environ 0,012 centime par question, 0,6 à 1,2 s, une mesure du 2026-11-24 ; Nemotron gratuit était limité en débit, 429),
    # comme toute variable vide.
    reranker_modele: str = MODELE_RERANKER_DEFAUT
    reranker_gardes: int = Field(default=10, ge=1)
    reranker_delai_secondes: float = Field(default=6.0, gt=0, le=15)
    reranker_url_base: str = URL_OPENROUTER
    # Couverture par le cours (refus hors cadre confirmé, 2026-11-24) : une question que la classification juge `hors_cadre` au
    # niveau du refus est contre-vérifiée par le cours (embedding, recherche, écart, reclassement, notation, sans génération)
    # sous ce délai GLOBAL (25 s : au-delà d'un essai de notation de 15 s et du reclassement de 6 s) ; au moins une note >= 1 : la
    # question est acceptée. Délai dépassé ou panne : acceptée (repli sûr).
    couverture_delai_secondes: float = Field(default=25.0, gt=0, le=45)
    # Seuil de couverture (décision du 2026-11-24) : la question signalée n'est acceptée que si au moins un passage est noté au moins
    # `COUVERTURE_NOTE_MIN` (2 : une note 1, « vaguement lié », ne suffit pas ; Q072 était acceptée à tort, Q086 notée 2 reste acceptée).
    couverture_note_min: int = Field(default=2, ge=1, le=3)
    # Complément web (story 3.11) : service de recherche appelé seulement pour les décisions `mixte` et `web`, après le
    # `Redactor`. Délai par appel (8 s, un nouvel essai dans l'adaptateur) ; plafond global du pipeline = 2 x ce délai + la
    # marge. Résultats : 5 au plus ; extrait court de 400 caractères au plus (plafond aussi appliqué dans le prompt). La clé
    # (`TAVILY_API_KEY`) reste côté serveur ; absente, le complément web est « non consulté » (jamais une erreur).
    tavily_url_base: str = "https://api.tavily.com"
    web_delai_secondes: float = Field(default=8.0, gt=0)
    web_marge_secondes: float = Field(default=4.0, ge=0)
    web_resultats_max: int = Field(default=5, ge=1, le=5)
    web_extrait_plafond_caracteres: int = Field(default=400, ge=50, le=400)
    # Résumé glissant d'une Session (stories 4.3 et 4.4) : un résumé est demandé quand `RESUME_SEUIL` messages `ok` ne sont pas
    # encore résumés, pour tous SAUF les `RESUME_FENETRE` derniers (fournis tels quels au contexte) ; au plus
    # `RESUME_MESSAGES_PAR_APPEL` messages par appel du petit modèle, chacun tronqué à `RESUME_MESSAGE_TRONQUE` caractères ;
    # le résumé produit et injecté dans les prompts ne dépasse jamais `RESUME_TAILLE_MAX` caractères.
    resume_seuil: int = Field(default=10, ge=2)
    resume_fenetre: int = Field(default=6, ge=1)
    resume_taille_max: int = Field(default=1500, ge=100)
    resume_messages_par_appel: int = Field(default=30, ge=1)
    resume_message_tronque: int = Field(default=1200, ge=100)
    # Conversation (story 9.1) : allumé, la classification rend aussi une intention (`classification_question_v4`) et une
    # salutation, un remerciement ou une demande de présentation reçoit une réponse préécrite, sans recherche ni génération.
    # Éteint (défaut) : prompt, schéma, appels et comportement d'avant. Activation prévue à la story 9.7.
    tuteur_conversation: bool = False
    # Complément hors des cours (story 9.2) : allumé, la classification dit aussi si la question est propre à la classe ou a
    # besoin du web (`classification_question_v5`), la notation est `notation_v3` et, hors de ces deux cas, la réponse peut
    # compléter les cours après le marqueur `[[HORS_COURS]]` (`reponse_v8`, `reponse_v9`), sans recherche web.
    # Éteint (défaut) : prompts, schémas, appels et comportement d'avant. Activation prévue à la story 9.7.
    tuteur_complement: bool = False
    # Exercice apporté par l'étudiant (story 9.4) : sans effet si `tuteur_complement` est éteint (voir `exercice_actif`). Actif, un
    # énoncé collé (12 000 caractères au plus) devient l'énoncé en cours de la Session (`classification_question_v6`,
    # `reponse_v10`, `reponse_v11`, migration 0028 requise). Éteint (défaut) : comportement d'avant, base sans 0028 comprise.
    tuteur_exercice: bool = False
    exercice_max_tokens: int = Field(default=6000, ge=100)  # borne de la génération sur la voie de l'exercice
    # Socle de l'agent (story 9.5, `chat.agent`) : boucle bornée à outils fermés. Éteint (défaut) : aucun outil n'est fourni à un
    # modèle. Pas encore branché à la conversation (story 9.6). Appels au modèle principal par message, nouveaux essais compris,
    # et délai total (appels au modèle et outils).
    tuteur_agent: bool = False
    agent_appels_max: int = Field(default=4, ge=1, le=4)
    agent_delai_max_secondes: float = Field(default=120.0, gt=0, allow_inf_nan=False)

    @property
    def exercice_actif(self) -> bool:
        """Les deux interrupteurs sont allumés : la voie de l'exercice existe."""
        return self.tuteur_complement and self.tuteur_exercice

    @property
    def quiz_actif(self) -> bool:
        """Les trois interrupteurs (`TUTEUR_AGENT`, `TUTEUR_COMPLEMENT`, `TUTEUR_EXERCICE`) sont allumés : la voie du quiz existe
        (story 9.6)."""
        return self.tuteur_agent and self.exercice_actif

    @property
    def longueur_max_question(self) -> int:
        """Longueur maximale d'un message, avant le classement (exposée par `/api/v1/me`)."""
        return 12000 if self.exercice_actif else 2000

    @property
    def origines_cors(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]

    @property
    def est_production(self) -> bool:
        return self.env == "production"

    @property
    def garde_production(self) -> bool:
        """Les gardes de production (DEBUG, proxy, limite par IP, CORS joker, `IP_SEL`, `CANARI_PROMPT`) s'appliquent aussi à `test_charge` : seul
        `est_production` (documentation de l'API, base de production) diffère, et `app.charge` ajoute ses propres conditions (liste fermée)."""
        return self.env in ("production", "test_charge")

    @property
    def secrets_a_proteger(self) -> tuple[str, ...]:
        """Valeurs de configuration qui ne doivent jamais apparaître dans une Réponse (story 5.7) : clés d'API et sel, d'au moins 8
        caractères. Jamais écrites ni journalisées ; comparées par `chat.controles`."""
        valeurs = (self.openai_api_key, self.groq_api_key, self.openrouter_api_key, self.tavily_api_key, self.langsmith_api_key, self.supabase_service_key, self.ip_sel)
        return tuple(v for v in valeurs if v and len(v.strip()) >= 8)

    @property
    def llm_cle_api(self) -> str | None:
        """Clé du fournisseur de modèles de langage choisi par `LLM_PROVIDER` (jamais journalisée)."""
        if self.llm_provider == "groq":
            return self.groq_api_key
        if self.llm_provider == "openrouter":
            return self.openrouter_api_key
        return self.openai_api_key

    @property
    def llm_url_effective(self) -> str:
        """Adresse de l'API de complétion : celle de Groq (compatible OpenAI) si `LLM_PROVIDER=groq`, sauf `LLM_URL_BASE` explicite."""
        if self.llm_url_base == URL_OPENAI:
            if self.llm_provider == "groq":
                return URL_GROQ
            if self.llm_provider == "openrouter":
                return URL_OPENROUTER
        return self.llm_url_base

    @property
    def embedding_fournisseur(self) -> str:
        """Fournisseur des embeddings : `EMBEDDING_PROVIDER`, sinon OpenRouter si les modèles de langage y passent, sinon OpenAI."""
        return self.embedding_provider or ("openrouter" if self.llm_provider == "openrouter" else "openai")

    @property
    def embedding_cle_api(self) -> str | None:
        return self.openrouter_api_key if self.embedding_fournisseur == "openrouter" else self.openai_api_key

    @property
    def embedding_url_effective(self) -> str:
        if self.embedding_fournisseur == "openrouter" and self.embedding_url_base == URL_OPENAI:
            return URL_OPENROUTER
        return self.embedding_url_base

    @property
    def reranker_actif(self) -> bool:
        """Reranker croisé branché : modèle renseigné ET clé OpenRouter présente (jamais journalisée)."""
        return bool(self.reranker_modele.strip()) and bool((self.openrouter_api_key or "").strip())

    @property
    def sel_ip(self) -> str:
        return self.ip_sel or "sel-local-non-production"

    @model_validator(mode="after")
    def _refuser_configuration_dangereuse(self) -> "Settings":
        if not self.origines_cors:
            raise ValueError("CORS_ORIGINS doit contenir au moins une origine")
        if self.generation_orpheline_secondes is None:
            self.generation_orpheline_secondes = self.generation_delai_max_secondes + 60
        elif self.generation_orpheline_secondes < self.generation_delai_max_secondes + 30:
            raise ValueError(
                "GENERATION_ORPHELINE_SECONDES doit dépasser GENERATION_DELAI_MAX_SECONDES d'au moins 30 secondes"
            )
        # Story 9.5 : agent allumé, son délai total reste sous celui d'une génération. Éteint : aucun refus de plus.
        if self.tuteur_agent and self.agent_delai_max_secondes >= self.generation_delai_max_secondes:
            raise ValueError("AGENT_DELAI_MAX_SECONDES doit être inférieur à GENERATION_DELAI_MAX_SECONDES")
        if self.quiz_actif and self.agent_appels_max < 2:  # un seul appel : aucun outil proposé, aucun quiz ne peut aboutir
            raise ValueError("AGENT_APPELS_MAX doit valoir au moins 2 quand la voie du quiz est active")
        if self.formats_autorises.strip().lower() != "pdf":
            raise ValueError("FORMATS_AUTORISES doit valoir exactement pdf (import PDF seulement en v1)")
        if self.embedding_dimension != 1536:
            raise ValueError("EMBEDDING_DIMENSION doit valoir exactement 1536 (colonne vector(1536))")
        if self.indexation_battement_perime_secondes <= 2 * self.indexation_battement_secondes:
            raise ValueError(
                "INDEXATION_BATTEMENT_PERIME_SECONDES doit être strictement supérieur "
                "à 2 x INDEXATION_BATTEMENT_SECONDES"
            )
        if self.passages_retenus > self.recherche_passages_max:
            raise ValueError("PASSAGES_RETENUS ne peut pas dépasser RECHERCHE_PASSAGES_MAX")
        # `RERANKER_MODELE=aucun` désactive le reranker. Vide = valeur par défaut (`mongodb/rerank-2.5-lite`), comme toute variable vide
        # (`env_ignore_empty`) : un `.env` recopié de `.env.example` garde donc le reranker actif.
        if self.reranker_modele.strip().lower() in VALEURS_RERANKER_DESACTIVE:
            self.reranker_modele = ""
        if self.reranker_actif:  # inactif (sans modèle ou sans clé) : réglages ignorés, jamais de refus
            if self.reranker_gardes < self.passages_retenus:
                raise ValueError("RERANKER_GARDES ne peut pas être inférieur à PASSAGES_RETENUS")
            if self.reranker_gardes > self.recherche_passages_max:
                raise ValueError("RERANKER_GARDES ne peut pas dépasser RECHERCHE_PASSAGES_MAX")
            try:
                url = urlsplit(self.reranker_url_base.strip())
                hote = url.hostname
            except ValueError:  # adresse mal formée (crochets IPv6, port invalide)
                url, hote = None, None
            if url is None or url.scheme != "https" or not hote:  # la clé part dans l'en-tête : jamais en clair ni vers une adresse mal formée
                raise ValueError("RERANKER_URL_BASE doit être une adresse https:// avec un nom d'hôte lorsque le reranker est actif")
        if self.passage_recouvrement_jetons >= self.passage_taille_jetons:
            raise ValueError(
                "PASSAGE_RECOUVREMENT_JETONS doit être inférieur à PASSAGE_TAILLE_JETONS"
            )
        if self.llm_description_max_caracteres > self.passage_longueur_max_caracteres:
            raise ValueError(
                "LLM_DESCRIPTION_MAX_CARACTERES ne peut pas dépasser PASSAGE_LONGUEUR_MAX_CARACTERES"
            )
        if self.resume_seuil <= self.resume_fenetre:
            raise ValueError("RESUME_SEUIL doit être strictement supérieur à RESUME_FENETRE")
        # Exigence de non-entraînement d'AR-69 levée le 2026-11-24 (décision de l'utilisateur) : OpenRouter est accepté en
        # production pour les modèles et les embeddings ; Groq reste un fournisseur d'essai, refusé en production.
        if self.llm_provider == "groq" and self.est_production:
            raise ValueError("LLM_PROVIDER=groq est interdit lorsque ENV=production (fournisseur d'essai, développement seulement)")
        if self.est_production:
            # Sans clé, le serveur démarrerait puis chaque appel aux modèles ou aux embeddings échouerait : refus au démarrage (nom seul, jamais la valeur).
            if not (self.llm_cle_api or "").strip():
                nom = "OPENROUTER_API_KEY" if self.llm_provider == "openrouter" else "OPENAI_API_KEY"
                raise ValueError(f"{nom} est requise lorsque ENV=production (clé du fournisseur des modèles de langage)")
            if not (self.embedding_cle_api or "").strip():
                nom = "OPENROUTER_API_KEY" if self.embedding_fournisseur == "openrouter" else "OPENAI_API_KEY"
                raise ValueError(f"{nom} est requise lorsque ENV=production (clé du fournisseur des embeddings)")
        if self.garde_production and self.debug:
            raise ValueError("DEBUG est interdit lorsque ENV=production")
        if self.garde_production and self.proxy_rang_ip < 1:
            raise ValueError("PROXY_RANG_IP doit valoir au moins 1 lorsque ENV=production (IP du proxy de confiance)")
        if self.garde_production and not self.limite_ip_active:
            raise ValueError("LIMITE_IP_ACTIVE ne peut pas être false lorsque ENV=production")
        if self.garde_production and "*" in self.origines_cors:
            raise ValueError("CORS_ORIGINS ne peut pas contenir * lorsque ENV=production")
        if self.garde_production and len("".join((self.ip_sel or "").split())) < 16:
            raise ValueError(
                "IP_SEL doit contenir au moins 16 caractères non blancs lorsque ENV=production"
            )
        if self.garde_production and len("".join((self.canari_prompt or "").split())) < 16:
            raise ValueError(
                "CANARI_PROMPT doit contenir au moins 16 caractères non blancs lorsque ENV=production"
            )
        production = (self.supabase_url_production or "").rstrip("/")
        if production and not self.est_production and self.supabase_url.rstrip("/") == production:
            raise ValueError(
                "SUPABASE_URL est celle de SUPABASE_URL_PRODUCTION : "
                "refusé lorsque ENV n'est pas production"
            )
        return self


def decrire_erreurs(exc: ValidationError) -> list[str]:
    """Messages lisibles qui nomment la variable sans jamais reproduire sa valeur."""
    lignes = []
    for erreur in exc.errors():
        nom = str(erreur["loc"][0]).upper() if erreur["loc"] else None
        if erreur["type"] == "missing":
            lignes.append(f"Variable requise absente ou vide : {nom}")
        elif erreur["type"] == "value_error":
            lignes.append(str(erreur["ctx"]["error"]))
        else:
            lignes.append(f"Valeur invalide pour {nom} ({erreur['type']})")
    return lignes


def charger_configuration() -> Settings:
    """Charge la configuration ou arrête le processus avec un code non nul."""
    try:
        return Settings()
    except ValidationError as exc:
        print("Configuration invalide :", file=sys.stderr)
        for ligne in decrire_erreurs(exc):
            print(f"  - {ligne}", file=sys.stderr)
        raise SystemExit(1) from None
