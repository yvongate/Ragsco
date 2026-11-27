"""Format Server-Sent Events : trames `event:` / `data:` (JSON) et commentaire de maintien de connexion."""

import asyncio
import json

from starlette.responses import StreamingResponse

EN_TETES_SSE = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
COMMENTAIRE_MAINTIEN = ": keep-alive\n\n"


def trame(nom: str, donnees: dict) -> str:
    """Une trame SSE ; le JSON tient sur une ligne (aucun saut de ligne dans `data:`)."""
    return f"event: {nom}\ndata: {json.dumps(donnees, ensure_ascii=False)}\n\n"


class ReponseFlux(StreamingResponse):
    """Réponse SSE dont `apres()` est appelée en toute circonstance (fin normale, coupure du client, annulation).

    Starlette ne ferme pas toujours le générateur à la coupure (ASGI 2.4 : `ClientDisconnect` à l'envoi, générateur
    abandonné, voire jamais démarré) : `apres` garantit la finalisation du message.
    """

    def __init__(self, contenu, apres, **kwargs) -> None:
        super().__init__(contenu, **kwargs)
        self._apres = apres

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await asyncio.shield(self._apres())
