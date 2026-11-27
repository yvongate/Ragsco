"""Export du schéma OpenAPI sans serveur, sans base et sans dépendre de /docs (stories 1.1 et 8.2).

Usage (depuis `backend/`) :
    python -m app.exporter_openapi --ecrire        écrit `docs/api/openapi.json` (fichier versionné, stable sous Git)
    python -m app.exporter_openapi [chemin]        écrit le schéma à `chemin` (même contenu)
    python -m app.exporter_openapi --verifier      échoue (code 1) si le fichier versionné diffère du schéma produit par le code

Le fichier est trié, indenté, sans date ni identifiant de machine : deux exports du même code sont identiques octet pour octet.
"""

import json
import sys
from pathlib import Path

from app.core.config import Settings
from app.main import creer_application

RACINE = Path(__file__).resolve().parents[1]
FICHIER_VERSIONNE = RACINE / "docs" / "api" / "openapi.json"


def construire_application():
    # Valeurs factices : aucune connexion n'est ouverte (le lifespan n'est pas exécuté)
    # et l'environnement réel n'est pas lu.
    settings = Settings(
        _env_file=None,
        env="test",
        database_url="postgresql://export@localhost/export",
        supabase_url="http://localhost:54321",
        supabase_service_key="export",
        cors_origins="http://localhost:3000",
        admin_email="export@example.com",
    )
    return creer_application(settings)


def construire_schema() -> dict:
    return construire_application().openapi()


def serialiser(schema: dict) -> str:
    """Texte canonique du fichier versionné : clés triées, indentation de 2, UTF-8, fin de ligne `\n` unique."""
    return json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--verifier" in args:
        if not FICHIER_VERSIONNE.exists() or FICHIER_VERSIONNE.read_bytes() != serialiser(construire_schema()).encode("utf-8"):
            print("docs/api/openapi.json n'est plus à jour : relancez `python -m app.exporter_openapi --ecrire`.", file=sys.stderr)
            return 1
        print("docs/api/openapi.json est à jour.")
        return 0
    destination = FICHIER_VERSIONNE if "--ecrire" in args or not args else Path(args[0])
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(serialiser(construire_schema()).encode("utf-8"))  # octets : jamais de conversion de fin de ligne
    print(f"Schéma OpenAPI écrit dans {destination}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
