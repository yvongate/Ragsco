"""Empreinte du code (story 7.12). Le module est dans `app.core.arbre` : l'application l'utilise aussi, sans jamais dépendre de l'évaluation."""

from app.core.arbre import DOSSIERS, EXCLUS_EVALS, EXTENSIONS, FICHIERS, RACINE_BACKEND, empreinte_code

__all__ = ["DOSSIERS", "EXCLUS_EVALS", "EXTENSIONS", "FICHIERS", "RACINE_BACKEND", "empreinte_code"]
