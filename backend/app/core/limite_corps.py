"""Limite de `Content-Length` des routes d'envoi de question (avant toute lecture du corps)."""

import re

from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.errors import reponse_erreur

_CHEMIN_QUESTION = re.compile(r"^/api/v1/sessions/[^/]+/messages$")
_CHEMIN_RENOMMAGE = re.compile(r"^/api/v1/sessions/[^/]+$")
OCTETS_MAX_RENOMMAGE = 4096  # titre (80 caractères utiles, 500 au plus avant normalisation) et enveloppe JSON


class LimiteCorpsQuestion:
    """Au-delà de `max_octets` annoncés : `422 QUESTION_TROP_LONGUE`, sans lire le corps ni écrire quoi que ce soit.

    Seule la longueur annoncée est contrôlée (un corps en morceaux sans longueur reste borné par le serveur).
    """

    def __init__(self, app: ASGIApp, max_octets: int) -> None:
        self.app = app
        self.max_octets = max_octets

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] == "POST" and _CHEMIN_QUESTION.match(scope["path"]):
            annonce = dict(scope["headers"]).get(b"content-length", b"")
            if annonce.isdigit() and int(annonce) > self.max_octets:
                reponse = reponse_erreur(422, "QUESTION_TROP_LONGUE", "Question trop longue.")
                await reponse(scope, receive, send)
                return
        if scope["type"] == "http" and scope["method"] == "PATCH" and _CHEMIN_RENOMMAGE.match(scope["path"]):
            annonce = dict(scope["headers"]).get(b"content-length", b"")
            if annonce.isdigit() and int(annonce) > OCTETS_MAX_RENOMMAGE:
                reponse = reponse_erreur(422, "REQUETE_INVALIDE", "Requête invalide.", details={"champ": "titre"})
                await reponse(scope, receive, send)
                return
        await self.app(scope, receive, send)
