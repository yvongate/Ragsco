"""Réexport (story 7.3) : le simulateur vit désormais dans `app/adapters/simules/llm_client.py` ; ce module garde les imports des tests existants."""

from app.adapters.simules.llm_client import *  # noqa: F401,F403
from app.adapters.simules.llm_client import _completer_ancienne_sortie  # noqa: F401
