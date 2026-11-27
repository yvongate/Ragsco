import subprocess
import sys

import pytest
from pydantic import ValidationError

from app.core.config import Settings, decrire_erreurs

REQUISES = ["ENV", "DATABASE_URL", "SUPABASE_URL", "SUPABASE_SERVICE_KEY", "CORS_ORIGINS", "ADMIN_EMAIL"]


def test_configuration_valide(faire_settings):
    s = faire_settings(CORS_ORIGINS="http://a.test/, http://b.test")
    assert s.origines_cors == ["http://a.test", "http://b.test"]
    assert s.debug is False


@pytest.mark.parametrize("nom", REQUISES)
def test_variable_requise_absente_est_nommee(variables_valides, nom):
    valeurs = {k.lower(): v for k, v in variables_valides.items() if k != nom}
    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=None, **valeurs)
    messages = decrire_erreurs(exc.value)
    assert any(nom in m for m in messages)


def test_variable_vide_equivaut_a_absente(monkeypatch, variables_valides):
    for k, v in variables_valides.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("ADMIN_EMAIL", "")
    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=None)
    assert any("ADMIN_EMAIL" in m for m in decrire_erreurs(exc.value))


def test_production_avec_debug_refusee(faire_settings):
    with pytest.raises(ValidationError) as exc:
        faire_settings(ENV="production", DEBUG=True)
    assert "DEBUG" in decrire_erreurs(exc.value)[0]


def test_etoile_cors_refusee_en_production(faire_settings):
    with pytest.raises(ValidationError) as exc:
        faire_settings(ENV="production", CORS_ORIGINS="*")
    assert "CORS_ORIGINS" in decrire_erreurs(exc.value)[0]


PROD = "https://prod.supabase.co"


def test_supabase_de_production_refuse_hors_production(faire_settings):
    for env in ("local", "test"):
        with pytest.raises(ValidationError) as exc:
            faire_settings(ENV=env, SUPABASE_URL=PROD + "/", SUPABASE_URL_PRODUCTION=PROD)
        assert "SUPABASE_URL" in decrire_erreurs(exc.value)[0]
        assert PROD not in decrire_erreurs(exc.value)[0]


def test_supabase_de_production_accepte_en_production(faire_settings):
    s = faire_settings(ENV="production", SUPABASE_URL=PROD, SUPABASE_URL_PRODUCTION=PROD)
    assert s.est_production


def test_garde_supabase_inactive_si_variable_vide(faire_settings):
    assert faire_settings(ENV="local", SUPABASE_URL=PROD).env == "local"


def test_projet_heberge_different_accepte_avec_env_local(faire_settings):
    s = faire_settings(ENV="local", SUPABASE_URL="https://dev.supabase.co", SUPABASE_URL_PRODUCTION=PROD)
    assert s.env == "local"


def test_fichier_env_chemin_absolu():
    from app.core.config import FICHIER_ENV

    assert FICHIER_ENV.is_absolute() and FICHIER_ENV.name == ".env"


def test_arret_au_demarrage_sans_fuite_de_valeur(tmp_path, variables_valides):
    """Le processus s'arrête (code non nul) en nommant la variable, sans afficher de valeur."""
    env = {k: v for k, v in variables_valides.items() if k != "ADMIN_EMAIL"}
    env["SUPABASE_SERVICE_KEY"] = "valeur-secrete-xyz"
    env["PATH"] = ""
    resultat = subprocess.run(
        [sys.executable, "-c", "from app.core.config import charger_configuration as c; c()"],
        env=env, cwd=tmp_path_to_backend(), capture_output=True, text=True,
    )  # fmt: skip
    assert resultat.returncode != 0
    assert "ADMIN_EMAIL" in resultat.stderr
    assert "valeur-secrete-xyz" not in resultat.stderr + resultat.stdout


def tmp_path_to_backend() -> str:
    from pathlib import Path

    return str(Path(__file__).resolve().parent.parent)


# --- Fournisseur de modèles : Groq pour essayer les modèles sans clé OpenAI (développement seulement) ---


def test_fournisseur_par_defaut_est_openai(faire_settings):
    s = faire_settings(OPENAI_API_KEY="cle-openai-factice", GROQ_API_KEY="cle-groq-factice")
    assert s.llm_cle_api == "cle-openai-factice"
    assert s.llm_url_effective == "https://api.openai.com/v1"


def test_groq_choisit_la_cle_et_l_adresse_de_groq(faire_settings):
    s = faire_settings(LLM_PROVIDER="groq", OPENAI_API_KEY="cle-openai-factice", GROQ_API_KEY="cle-groq-factice")
    assert s.llm_cle_api == "cle-groq-factice"
    assert s.llm_url_effective == "https://api.groq.com/openai/v1"


def test_groq_cle_lue_sous_le_nom_groq(faire_settings):
    s = faire_settings(LLM_PROVIDER="groq", GROQ="cle-groq-factice")
    assert s.llm_cle_api == "cle-groq-factice"


def test_groq_adresse_explicite_prioritaire(faire_settings):
    s = faire_settings(LLM_PROVIDER="groq", GROQ_API_KEY="cle-groq-factice", LLM_URL_BASE="http://proxy.test/v1")
    assert s.llm_url_effective == "http://proxy.test/v1"


def test_fournisseur_inconnu_refuse(faire_settings):
    with pytest.raises(ValidationError) as exc:
        faire_settings(LLM_PROVIDER="inconnu")
    assert any("LLM_PROVIDER" in m for m in decrire_erreurs(exc.value))


def test_groq_refuse_en_production(faire_settings):
    with pytest.raises(ValidationError) as exc:
        faire_settings(ENV="production", LLM_PROVIDER="groq")
    assert any("LLM_PROVIDER" in m for m in decrire_erreurs(exc.value))


def test_cle_groq_protegee_contre_les_fuites(faire_settings):
    s = faire_settings(LLM_PROVIDER="groq", GROQ_API_KEY="cle-groq-factice-12345")
    assert "cle-groq-factice-12345" in s.secrets_a_proteger


# --- Fournisseur OpenRouter (accepté en production depuis le 2026-11-24) ---


def test_openrouter_choisit_la_cle_et_l_adresse_pour_les_modeles_et_les_embeddings(faire_settings):
    s = faire_settings(LLM_PROVIDER="openrouter", OPENAI_API_KEY="cle-openai-factice", OPENROUTER_API_KEY="cle-or-factice")
    assert s.llm_cle_api == "cle-or-factice" and s.llm_url_effective == "https://openrouter.ai/api/v1"
    assert s.embedding_cle_api == "cle-or-factice" and s.embedding_url_effective == "https://openrouter.ai/api/v1"


def test_openrouter_cle_lue_sous_le_nom_openrouter(faire_settings):
    assert faire_settings(LLM_PROVIDER="openrouter", OPENROUTER="cle-or-factice").llm_cle_api == "cle-or-factice"


def test_openrouter_embeddings_peuvent_rester_chez_openai(faire_settings):
    s = faire_settings(LLM_PROVIDER="openrouter", EMBEDDING_PROVIDER="openai", OPENAI_API_KEY="cle-openai-factice", OPENROUTER_API_KEY="cle-or-factice")
    assert s.embedding_cle_api == "cle-openai-factice" and s.embedding_url_effective == "https://api.openai.com/v1"


def test_groq_laisse_les_embeddings_chez_openai(faire_settings):
    s = faire_settings(LLM_PROVIDER="groq", OPENAI_API_KEY="cle-openai-factice", GROQ_API_KEY="cle-groq-factice")
    assert s.embedding_cle_api == "cle-openai-factice" and s.embedding_url_effective == "https://api.openai.com/v1"


def test_openrouter_accepte_en_production(faire_settings):
    # Exigence de non-entraînement d'AR-69 levée le 2026-11-24 : modèles et embeddings via OpenRouter en production.
    s = faire_settings(ENV="production", LLM_PROVIDER="openrouter", EMBEDDING_PROVIDER="openrouter", OPENROUTER_API_KEY="cle-or-factice")
    assert s.est_production and s.llm_cle_api == "cle-or-factice" and s.embedding_fournisseur == "openrouter"
    assert s.llm_url_effective == "https://openrouter.ai/api/v1" and s.embedding_url_effective == "https://openrouter.ai/api/v1"


def test_openrouter_sans_cle_refuse_en_production(faire_settings):
    with pytest.raises(ValidationError) as exc:
        faire_settings(ENV="production", LLM_PROVIDER="openrouter", OPENAI_API_KEY=None)
    assert any("OPENROUTER_API_KEY" in m for m in decrire_erreurs(exc.value))


def test_openrouter_avec_embeddings_openai_exige_la_cle_openai_en_production(faire_settings):
    with pytest.raises(ValidationError) as exc:
        faire_settings(ENV="production", LLM_PROVIDER="openrouter", EMBEDDING_PROVIDER="openai", OPENROUTER_API_KEY="cle-or-factice", OPENAI_API_KEY=None)
    assert any("OPENAI_API_KEY" in m for m in decrire_erreurs(exc.value))
    s = faire_settings(ENV="production", LLM_PROVIDER="openrouter", EMBEDDING_PROVIDER="openai", OPENROUTER_API_KEY="cle-or-factice", OPENAI_API_KEY="cle-openai-factice")
    assert s.embedding_cle_api == "cle-openai-factice"


def test_cle_openai_requise_en_production(faire_settings):
    with pytest.raises(ValidationError) as exc:
        faire_settings(ENV="production", OPENAI_API_KEY=None)
    assert any("OPENAI_API_KEY" in m for m in decrire_erreurs(exc.value))


def test_cle_openrouter_protegee_contre_les_fuites(faire_settings):
    s = faire_settings(LLM_PROVIDER="openrouter", OPENROUTER_API_KEY="cle-or-factice-12345")
    assert "cle-or-factice-12345" in s.secrets_a_proteger


def test_mmr_lambda_par_defaut_et_transmis_au_pipeline(faire_settings):
    from app.modules.chat.pipeline import ParametresPipeline

    s = faire_settings()
    assert s.mmr_lambda == 0.7 and ParametresPipeline.depuis(s).mmr_lambda == 0.7
    assert ParametresPipeline.depuis(faire_settings(MMR_LAMBDA="1")).mmr_lambda == 1.0
    assert faire_settings(MMR_LAMBDA="0").mmr_lambda == 0.0


@pytest.mark.parametrize("valeur", ["-0.1", "1.01", "abc"])
def test_mmr_lambda_hors_de_0_1_refuse(faire_settings, valeur):
    with pytest.raises(ValidationError) as exc:
        faire_settings(MMR_LAMBDA=valeur)
    assert any("MMR_LAMBDA" in m for m in decrire_erreurs(exc.value))


def test_reranker_par_defaut_actif_seulement_avec_une_cle(faire_settings, monkeypatch):
    from app.modules.chat.pipeline import ParametresPipeline

    monkeypatch.delenv("RERANKER_MODELE", raising=False)  # variable absente : défaut du code
    s = faire_settings()
    assert s.reranker_modele == "mongodb/rerank-2.5-lite" and not s.reranker_actif  # aucune clé OpenRouter
    assert s.reranker_gardes == 10 and s.reranker_delai_secondes == 6.0 and s.reranker_url_base == "https://openrouter.ai/api/v1"
    parametres = ParametresPipeline.depuis(s)
    assert (parametres.reranker_gardes, parametres.delai_reclassement) == (10, 6.0)
    assert faire_settings(OPENROUTER_API_KEY="cle-or-factice").reranker_actif
    assert not faire_settings(OPENROUTER_API_KEY="   ").reranker_actif
    # Inactif : les bornes de RERANKER_GARDES ne refusent aucune configuration existante.
    assert faire_settings(RECHERCHE_PASSAGES_MAX="8").recherche_passages_max == 8


def test_reranker_sans_cle_jamais_de_refus_meme_en_production(faire_settings, monkeypatch):
    monkeypatch.delenv("RERANKER_MODELE", raising=False)
    assert not faire_settings(RERANKER_MODELE="mongodb/rerank-2.5-lite").reranker_actif
    s = faire_settings(ENV="production")
    assert s.est_production and s.reranker_modele and not s.reranker_actif
    # Autorisé en production avec la clé (AR-69 levée le 2026-11-24).
    assert faire_settings(ENV="production", OPENROUTER_API_KEY="cle-or-factice").reranker_actif


@pytest.mark.parametrize("valeur", ["aucun", "AUCUN", " off ", "none", "désactivé"])
def test_reranker_modele_aucun_le_desactive(faire_settings, valeur):
    s = faire_settings(RERANKER_MODELE=valeur, OPENROUTER_API_KEY="cle-or-factice")
    assert s.reranker_modele == "" and not s.reranker_actif


def test_reranker_modele_vide_garde_le_defaut_comme_toute_variable(faire_settings, monkeypatch):
    # `.env` recopié de `.env.example` (`RERANKER_MODELE=` vide) : le reranker reste actif (défaut du code, `env_ignore_empty`).
    monkeypatch.setenv("RERANKER_MODELE", "")
    s = faire_settings(OPENROUTER_API_KEY="cle-or-factice")
    assert s.reranker_modele == "mongodb/rerank-2.5-lite" and s.reranker_actif


@pytest.mark.parametrize(
    ("variables", "nom"),
    [
        ({"RERANKER_GARDES": "4"}, "PASSAGES_RETENUS"),  # sous PASSAGES_RETENUS (5)
        ({"RERANKER_GARDES": "21"}, "RECHERCHE_PASSAGES_MAX"),  # au-dessus de RECHERCHE_PASSAGES_MAX (20)
        ({"RERANKER_GARDES": "0"}, "RERANKER_GARDES"),
        ({"RERANKER_DELAI_SECONDES": "0"}, "RERANKER_DELAI_SECONDES"),
        ({"RERANKER_DELAI_SECONDES": "15.5"}, "RERANKER_DELAI_SECONDES"),
    ],
)
def test_reranker_bornes_refusees(faire_settings, variables, nom):
    with pytest.raises(ValidationError) as exc:
        faire_settings(RERANKER_MODELE="m", OPENROUTER_API_KEY="cle-or-factice", **variables)
    assert any(nom in m for m in decrire_erreurs(exc.value))


def test_reranker_bornes_acceptees(faire_settings):
    s = faire_settings(RERANKER_MODELE="m", OPENROUTER_API_KEY="cle-or-factice", RERANKER_GARDES="5", RERANKER_DELAI_SECONDES="15")
    assert (s.reranker_gardes, s.reranker_delai_secondes) == (5, 15.0)
    assert faire_settings(RERANKER_MODELE="m", OPENROUTER_API_KEY="cle-or-factice", RERANKER_GARDES="20").reranker_gardes == 20


@pytest.mark.parametrize("url", ["http://openrouter.ai/api/v1", "openrouter.ai/api/v1", "https://", "https:///api", "ftp://hote", "https://[mal-forme"])
def test_reranker_url_base_https_avec_hote_exigee(faire_settings, url):
    with pytest.raises(ValidationError) as exc:
        faire_settings(RERANKER_MODELE="m", OPENROUTER_API_KEY="cle-or-factice", RERANKER_URL_BASE=url)
    messages = decrire_erreurs(exc.value)
    assert any("RERANKER_URL_BASE" in m for m in messages)


def test_reranker_url_base_acceptee_ou_ignoree_si_desactive(faire_settings):
    s = faire_settings(RERANKER_MODELE="m", OPENROUTER_API_KEY="cle-or-factice", RERANKER_URL_BASE="https://passerelle.example/api/v1")
    assert s.reranker_url_base == "https://passerelle.example/api/v1"
    assert faire_settings(RERANKER_URL_BASE="http://local").reranker_url_base == "http://local"  # désactivé : non vérifiée


def test_couverture_delai_par_defaut_borne_et_transmis(faire_settings):
    from app.modules.chat.pipeline import ParametresPipeline

    defaut = faire_settings()
    assert defaut.couverture_delai_secondes == 25.0  # au-delà d'un essai de notation (15 s) et du reclassement (6 s)
    assert ParametresPipeline.depuis(defaut).delai_couverture == 25.0
    assert ParametresPipeline.depuis(faire_settings(COUVERTURE_DELAI_SECONDES="40")).delai_couverture == 40.0
    for invalide in ("0", "46"):
        with pytest.raises(ValidationError):
            faire_settings(COUVERTURE_DELAI_SECONDES=invalide)


def test_couverture_note_min_par_defaut_bornee_et_transmise(faire_settings):
    from app.modules.chat.pipeline import ParametresPipeline

    defaut = faire_settings()
    assert defaut.couverture_note_min == 2 and ParametresPipeline.depuis(defaut).couverture_note_min == 2
    assert ParametresPipeline.depuis(faire_settings(COUVERTURE_NOTE_MIN="3")).couverture_note_min == 3
    for invalide in ("0", "4"):
        with pytest.raises(ValidationError):
            faire_settings(COUVERTURE_NOTE_MIN=invalide)
