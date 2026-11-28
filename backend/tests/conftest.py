import os
import uuid

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from app.core.config import Settings

VARIABLES_APP = (
    "ENV", "DEBUG", "DATABASE_URL", "DATABASE_URL_MIGRATIONS", "DATABASE_URL_LECTURE",
    "SUPABASE_URL", "SUPABASE_URL_PRODUCTION", "SUPABASE_SERVICE_KEY", "DELAI_VERROU_MIGRATIONS", "CORS_ORIGINS", "ADMIN_EMAIL",
    "IP_SEL", "CANARI_PROMPT", "PROXY_RANG_IP", "JWKS_TTL_SECONDES", "TAILLE_MAX_FICHIER_OCTETS", "BUCKET_DOCUMENTS",
    "INDEXATION_AUTOMATIQUE", "EMBEDDING_MODELE", "EMBEDDING_DIMENSION", "EMBEDDING_URL_BASE", "EMBEDDING_DELAI_SECONDES",
    "EMBEDDING_LOT_TAILLE", "PASSAGE_TAILLE_JETONS", "PASSAGE_RECOUVREMENT_JETONS", "INDEXATION_PAGES_MAX",
    "INDEXATION_DELAI_BASE_SECONDES", "INDEXATION_DELAI_PAR_PAGE_SECONDES", "INDEXATION_BATTEMENT_SECONDES",
    "INDEXATION_BATTEMENT_PERIME_SECONDES", "INDEXATION_BALAYAGE_SECONDES",
    "INDEXATION_TENTATIVES_MAX", "PASSAGE_LONGUEUR_MAX_CARACTERES", "MODELE_VISION", "MODELE_PETIT",
    "LLM_URL_BASE", "LLM_DELAI_VISION_SECONDES", "LLM_DELAI_PETIT_SECONDES", "LLM_DESCRIPTION_MAX_CARACTERES",
    "PAGE_IMAGE_GRAND_COTE_PX", "PAGE_IMAGE_QUALITE_WEBP", "SSE_MAINTIEN_SECONDES",
    "MODELE_PRINCIPAL", "LLM_DELAI_INACTIVITE_FLUX_SECONDES", "RECHERCHE_CANDIDATS", "RECHERCHE_PASSAGES_MAX",
    "RRF_CONSTANTE", "HNSW_EF_SEARCH_REPLI", "PASSAGES_RETENUS", "MMR_LAMBDA", "REPONSE_IMAGES_MAX", "PASSAGE_PROMPT_LONGUEUR_MAX_CARACTERES",
    "RECHERCHE_DELAI_SECONDES", "PREMIER_JETON_DELAI_SECONDES", "CONTEXTE_MESSAGES_NOMBRE", "CONTEXTE_MESSAGE_PLAFOND_CARACTERES", "REECRITURE_MARGE_SECONDES",
    "NOTATION_MARGE_SECONDES", "NOTATION_PASSAGE_PLAFOND_CARACTERES", "FONDEMENT_SECOND_AVIS", "FONDEMENT_REGENERATION", "MODELE_JUGE",
    "RERANKER_MODELE", "RERANKER_GARDES", "RERANKER_DELAI_SECONDES", "RERANKER_URL_BASE", "COUVERTURE_DELAI_SECONDES", "COUVERTURE_NOTE_MIN",
    "TUTEUR_CONVERSATION", "TUTEUR_COMPLEMENT", "TUTEUR_EXERCICE", "EXERCICE_MAX_TOKENS", "TUTEUR_AGENT", "AGENT_APPELS_MAX", "AGENT_DELAI_MAX_SECONDES", "TAVILY_API_KEY", "TAVILY_URL_BASE", "WEB_DELAI_SECONDES", "WEB_MARGE_SECONDES", "WEB_RESULTATS_MAX",
    "WEB_EXTRAIT_PLAFOND_CARACTERES",
    "RESUME_SEUIL", "RESUME_FENETRE", "RESUME_TAILLE_MAX", "RESUME_MESSAGES_PAR_APPEL", "RESUME_MESSAGE_TRONQUE",
    "LIMITE_IP_ACTIVE", "LIMITE_IP_PAR_MINUTE", "LIMITE_QUESTIONS_PAR_MINUTE", "FLUX_SIMULTANES_MAX",
    "FLUX_SIMULTANES_RETRY_AFTER_SECONDES",
)  # fmt: skip


@pytest.fixture(autouse=True)
def environnement_isole(monkeypatch):
    """Les tests ne dépendent jamais du .env ni des variables du conteneur."""
    for nom in VARIABLES_APP:
        monkeypatch.delenv(nom, raising=False)
    # Le reranker croisé est actif par défaut dès qu'une clé OpenRouter existe : jamais d'appel réel au fournisseur dans les tests
    # (`RERANKER_MODELE=aucun` le désactive ; les tests qui en ont besoin le renseignent explicitement).
    monkeypatch.setenv("RERANKER_MODELE", "aucun")


@pytest.fixture
def variables_valides() -> dict[str, str]:
    return {
        "ENV": "test",
        "DATABASE_URL": "postgresql://u:p@localhost/db",
        "SUPABASE_URL": "http://localhost:54321",
        "SUPABASE_SERVICE_KEY": "cle-de-test",
        "CORS_ORIGINS": "http://localhost:3000",
        "ADMIN_EMAIL": "admin@example.com",
        "IP_SEL": "sel-de-test-assez-long",
        "CANARI_PROMPT": "canari-de-test-assez-long-0123456789",
        # Les tests pilotent l'indexation directement : aucune tâche automatique en arrière-plan.
        "INDEXATION_AUTOMATIQUE": "false",
        # Story 5.2 : les limites de débit sont coupées ou relevées par défaut (les compteurs écriraient dans `limites_debit` et
        # les suites existantes envoient bien plus de 10 questions par minute) ; `test_limites_debit.py` les rétablit.
        "LIMITE_IP_ACTIVE": "false",
        "LIMITE_QUESTIONS_PAR_MINUTE": "100000",
        "FLUX_SIMULTANES_MAX": "1000",
    }


@pytest.fixture
def faire_settings(variables_valides, monkeypatch):
    # Le fournisseur d'essai du développeur (`.env` injecté dans le conteneur) ne doit pas influencer ces tests de configuration.
    # Comparaison sans casse : pydantic lit les variables sans tenir compte de la casse (`Openrouter` vaut `OPENROUTER`).
    noms = {"LLM_PROVIDER", "EMBEDDING_PROVIDER", "GROQ_API_KEY", "OPENROUTER_API_KEY", "GROQ", "OPENROUTER"}
    for nom in [n for n in os.environ if n.upper() in noms]:
        monkeypatch.delenv(nom, raising=False)

    def _faire(**surcharges) -> Settings:
        valeurs = {**variables_valides, **surcharges}
        if valeurs.get("ENV") == "production" and "LIMITE_IP_ACTIVE" not in surcharges:
            valeurs.pop("LIMITE_IP_ACTIVE")  # la production exige la limite par IP (valeur par défaut : active)
        if valeurs.get("ENV") == "production" and "OPENAI_API_KEY" not in surcharges:
            valeurs["OPENAI_API_KEY"] = "cle-openai-factice-de-production"  # la production exige la clé du fournisseur (modèles, embeddings)
        return Settings(_env_file=None, **{k.lower(): v for k, v in valeurs.items()})

    return _faire


@pytest.fixture(scope="session")
def url_admin_postgres() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.fail("TEST_DATABASE_URL absente : lancez `docker compose run --rm backend pytest`.")
    return url


@pytest.fixture
def base_vierge(url_admin_postgres):
    """Base Postgres neuve (créée puis supprimée) ; renvoie sa chaîne de connexion."""
    nom = f"test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(url_admin_postgres, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nom)))
    try:
        yield make_conninfo(url_admin_postgres, dbname=nom)
    finally:
        with psycopg.connect(url_admin_postgres, autocommit=True) as admin:
            admin.execute(
                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(nom))
            )
