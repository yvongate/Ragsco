"""Journaux JSON. Jamais de corps de requête, d'en-tête Authorization, d'e-mail ni d'IP."""

import json
import logging
import sys
from datetime import datetime, timezone

from app.core.contexte import request_id_var

# Champs ajoutés via `extra=` qui ont le droit d'apparaître dans les journaux.
_CHAMPS_AUTORISES = (
    "methode", "chemin", "statut", "duree_ms", "etat", "document_id", "taille_octets", "nb_items",
    "tentative", "code_erreur", "nb_pages", "nb_passages", "version_vector", "recherche",
)  # fmt: skip


class FormatJson(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        ligne = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "niveau": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        for champ in _CHAMPS_AUTORISES:
            if hasattr(record, champ):
                ligne[champ] = getattr(record, champ)
        if record.exc_info and record.exc_info[0] is not None:
            # Type seul : le détail d'une exception peut contenir des valeurs sensibles.
            ligne["exception"] = record.exc_info[0].__name__
        return json.dumps(ligne, ensure_ascii=False)


def configurer_journaux(debug: bool = False) -> None:
    gestionnaire = logging.StreamHandler(sys.stdout)
    gestionnaire.setFormatter(FormatJson())
    racine = logging.getLogger()
    racine.handlers = [gestionnaire]
    racine.setLevel(logging.DEBUG if debug else logging.INFO)
    for nom in ("uvicorn", "uvicorn.error"):
        journal = logging.getLogger(nom)
        journal.handlers = []
        journal.propagate = True
    # Le journal d'accès d'uvicorn contient l'adresse IP du client : il reste coupé.
    acces = logging.getLogger("uvicorn.access")
    acces.handlers = []
    acces.propagate = False
    acces.disabled = True
