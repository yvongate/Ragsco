"""Story 8.6 : tableau des variables (jamais périmé), `.env.example` complet, Dockerfile prêt pour la production, démarrage en `ENV=production`
avec une configuration FACTICE complète (aucun secret réel, aucun réseau, aucune connexion)."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings, decrire_erreurs
from app.main import creer_application

BACKEND = Path(__file__).resolve().parents[1]
RACINE_DEPOT = BACKEND.parent  # `/` dans le conteneur
VARIABLES = RACINE_DEPOT / "docs" / "exploitation" / "variables.md"
RENDER = RACINE_DEPOT / "docs" / "exploitation" / "render-backend.md"
ENV_EXAMPLE = RACINE_DEPOT / ".env.example"
DOCKERFILE = BACKEND / "Dockerfile"
COMPOSE = RACINE_DEPOT / "docker-compose.yml"

CHAMPS = {nom.upper() for nom in Settings.model_fields}
JAMAIS_DANS_RENDER = ("MODELE_JUGE", "DATABASE_URL_MIGRATIONS", "DATABASE_URL_LECTURE")
MOTIF_SECRET = r"postgres(ql)?://[^<\s]*:[^<\s@]+@|eyJ[A-Za-z0-9_-]{10,}|sk-[A-Za-z0-9]{10,}"
TITRE_CONFIG = "Variables de `core/config.py`"

PRODUCTION_FACTICE = {
    "ENV": "production",
    "DATABASE_URL": "postgresql://ragsco_app.factice:factice@hote-factice.invalid:5432/postgres",
    "SUPABASE_URL": "https://factice.supabase.co",
    "SUPABASE_SERVICE_KEY": "cle-de-service-factice-0123456789",
    "CORS_ORIGINS": "https://ragsco-factice.example",
    "ADMIN_EMAIL": "admin@exemple.test",
    "OPENAI_API_KEY": "cle-openai-factice-0123456789",
    "TAVILY_API_KEY": "cle-tavily-factice-0123456789",
    "MODELE_PRINCIPAL": "modele-principal-factice",
    "MODELE_PETIT": "modele-petit-factice",
    "MODELE_VISION": "modele-vision-factice",
    "CANARI_PROMPT": "canari-factice-0123456789-abcdef",
    "IP_SEL": "sel-factice-0123456789-abcdef-xyz",
    "PROXY_RANG_IP": "1",
    "INDEXATION_AUTOMATIQUE": "false",  # le test ne lance ni tâche de fond ni connexion
}


def lignes_de_table(texte: str, titre: str) -> list[str]:
    """Lignes de la table qui suit le titre `## <titre>` (jusqu'au titre suivant)."""
    debut = texte.index(f"## {titre}")
    fin = texte.find("\n## ", debut + 1)
    return [ligne for ligne in texte[debut: fin if fin != -1 else None].splitlines() if ligne.startswith("| `")]


@pytest.mark.skipif(not VARIABLES.exists(), reason="document non monté dans ce conteneur")
class TestVariables:
    texte = VARIABLES.read_text(encoding="utf-8") if VARIABLES.exists() else ""

    def decrites(self) -> list[str]:
        return [re.match(r"\| `([A-Z0-9_]+)`", ligne).group(1) for ligne in lignes_de_table(self.texte, TITRE_CONFIG)]

    def test_chaque_variable_de_config_est_decrite_et_inversement(self):
        decrites = self.decrites()
        assert len(decrites) == len(set(decrites)), "variable décrite deux fois"
        assert CHAMPS - set(decrites) == set(), "variable de config.py non décrite dans variables.md"
        assert set(decrites) - CHAMPS == set(), "variable décrite mais absente de config.py"

    def test_colonnes_completes_et_sensibilite_valide(self):
        for ligne in lignes_de_table(self.texte, TITRE_CONFIG) + lignes_de_table(self.texte, "Autres variables"):
            colonnes = [c.strip() for c in ligne.strip("|").split("|")]
            assert len(colonnes) == 7 and all(colonnes), ligne
            assert colonnes[5] in ("secret", "publique"), ligne

    def test_jamais_dans_render(self):
        for nom in JAMAIS_DANS_RENDER:
            ligne = next(ligne for ligne in lignes_de_table(self.texte, TITRE_CONFIG) if ligne.startswith(f"| `{nom}`"))
            assert "JAMAIS dans Render" in ligne, nom
        assert "JAMAIS saisis dans Render" in self.texte and "clés de sauvegarde" in self.texte and ".env` d'évaluation" in self.texte

    def test_secrets_marques_secrets(self):
        for nom in ("DATABASE_URL", "DATABASE_URL_MIGRATIONS", "DATABASE_URL_LECTURE", "SUPABASE_SERVICE_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY", "TAVILY_API_KEY", "IP_SEL", "CANARI_PROMPT", "LANGSMITH_API_KEY"):
            ligne = next(ligne for ligne in lignes_de_table(self.texte, TITRE_CONFIG) if ligne.startswith(f"| `{nom}`"))
            assert "| secret |" in ligne, nom

    def test_aucune_valeur_secrete_dans_le_document(self):
        assert not re.search(MOTIF_SECRET, self.texte)


@pytest.mark.skipif(not ENV_EXAMPLE.exists(), reason=".env.example non monté dans ce conteneur")
def test_env_example_declare_chaque_variable_sans_valeur():
    texte = ENV_EXAMPLE.read_text(encoding="utf-8")
    declarees = set(re.findall(r"^([A-Z0-9_]+)=", texte, flags=re.M))
    assert CHAMPS - declarees == set()
    assert not re.search(r"^[A-Z0-9_]+=\S", texte, flags=re.M), "`.env.example` ne porte aucune valeur"


@pytest.mark.skipif(not RENDER.exists(), reason="procédure non montée dans ce conteneur")
def test_procedure_render_contient_les_elements_exiges():
    texte = RENDER.read_text(encoding="utf-8")
    for extrait in (
        "/health", "aucune région n'est imposée", "Free", "Manual Deploy", "Auto-Deploy", "Docker", "CORS_ORIGINS", "PROXY_RANG_IP", "CANARI_PROMPT", "IP_SEL", "ENV=production",
        "python -m app.exploitation configuration", "python -m app.exploitation http", "X-Forwarded-For", "render-<AAAA-MM-JJ>.md", "Réveil du serveur",
        "migrations, backend Render, frontend Vercel", "variables.md", "plan payant", "AD-22", "LANGSMITH", "aucun `render.yaml`",
    ):
        assert extrait in texte, extrait
    assert not re.search(MOTIF_SECRET, texte)


def test_dockerfile_pret_pour_la_production():
    texte = DOCKERFILE.read_text(encoding="utf-8")
    instructions = [ligne.strip() for ligne in texte.splitlines() if ligne.strip() and not ligne.strip().startswith("#")]
    assert "--reload" not in " ".join(instructions)
    assert not any(ligne.startswith("VOLUME") for ligne in instructions)
    utilisateur = [ligne for ligne in instructions if ligne.startswith("USER ")]
    assert utilisateur and utilisateur[-1] not in ("USER root", "USER 0", "USER 0:0")
    commande = next(ligne for ligne in instructions if ligne.startswith("CMD "))
    for extrait in ("${PORT:-8000}", "--factory", "--host", "0.0.0.0", "--no-access-log"):
        assert extrait in commande, extrait
    assert "ARG AVEC_TESTS=0" in texte and "pip uninstall -y pytest" in texte
    assert texte.index("COPY requirements.txt") < texte.index("COPY . .")


@pytest.mark.skipif(not COMPOSE.exists(), reason="docker-compose.yml non monté dans ce conteneur")
def test_compose_de_developpement_conserve_rechargement_et_tests():
    texte = COMPOSE.read_text(encoding="utf-8")
    assert "--reload" in texte and 'AVEC_TESTS: "1"' in texte and "./backend:/code" in texte


def appliquer(monkeypatch, valeurs: dict[str, str]) -> Settings:
    # Le fournisseur d'essai du développeur (`.env`, injecté dans le conteneur) ne doit pas se retrouver dans une configuration de production simulée.
    for nom in ("LLM_PROVIDER", "EMBEDDING_PROVIDER"):
        monkeypatch.delenv(nom, raising=False)
    for nom, valeur in valeurs.items():
        monkeypatch.setenv(nom, valeur)
    return Settings(_env_file=None)


def test_demarrage_en_production_avec_configuration_factice_complete(monkeypatch):
    reglages = appliquer(monkeypatch, PRODUCTION_FACTICE)
    assert reglages.est_production and reglages.garde_production and not reglages.debug
    assert reglages.origines_cors == ["https://ragsco-factice.example"] and reglages.proxy_rang_ip == 1 and reglages.limite_ip_active
    client = TestClient(creer_application(reglages, pool=object()))
    for chemin in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(chemin).status_code == 404, chemin


@pytest.mark.parametrize(
    ("variable", "valeur"),
    [
        ("DEBUG", "true"),
        ("CORS_ORIGINS", "*"),
        ("PROXY_RANG_IP", "0"),
        ("LIMITE_IP_ACTIVE", "false"),
        ("IP_SEL", "court"),
        ("CANARI_PROMPT", "court"),
    ],
)
def test_production_refuse_les_combinaisons_dangereuses(monkeypatch, variable, valeur):
    with pytest.raises(ValidationError) as exc:
        appliquer(monkeypatch, {**PRODUCTION_FACTICE, variable: valeur})
    assert any(variable in ligne for ligne in decrire_erreurs(exc.value))


@pytest.mark.parametrize("variable", ["DATABASE_URL", "SUPABASE_URL", "SUPABASE_SERVICE_KEY", "CORS_ORIGINS", "ADMIN_EMAIL", "IP_SEL", "CANARI_PROMPT"])
def test_production_sans_variable_requise_est_refusee(monkeypatch, variable):
    with pytest.raises(ValidationError):
        appliquer(monkeypatch, {k: v for k, v in PRODUCTION_FACTICE.items() if k != variable})
