"""Alias conservé (story 8.2) : l'export vit dans `app/exporter_openapi.py` (`python -m app.exporter_openapi --ecrire`).

Ce module garde les imports des tests existants (`construire_schema`) et la forme `python -m app.openapi_export [chemin]`."""

import sys

from app.exporter_openapi import construire_schema, main  # noqa: F401

if __name__ == "__main__":
    sys.exit(main())
