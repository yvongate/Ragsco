"""Limite de débit par IP (story 5.2, temps 1 de la requête) : s'applique à toute requête de `/api/v1`, AVANT la vérification
du jeton et avant toute lecture de la base autre que `limites_debit`. `/health` (hors de `/api/v1`, ping externe) n'est ni
compté ni refusé.

L'adresse vient du seul en-tête du proxy de confiance (`PROXY_RANG_IP`), est hachée avec un sel (`IP_SEL`) et n'est jamais
écrite en clair. Au-delà de la limite : `429 RATE_LIMITED` avec `retry_after` et en-tête `Retry-After` ; base des limites
indisponible (5 s) : `503 SERVICE_INDISPONIBLE` (jamais « autorisé par défaut »).
"""

import logging

from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.errors import ErreurApplicative, reponse_erreur
from app.modules.guardrails import service

journal = logging.getLogger("app.guardrails")
PREFIXE_API = "/api/v1"
FENETRE_SECONDES = 60  # fenêtre fixe d'une minute


def _concerne(chemin: str) -> bool:
    return chemin == PREFIXE_API or chemin.startswith(PREFIXE_API + "/")


class LimiteIp:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _concerne(scope["path"]):
            await self.app(scope, receive, send)
            return
        application = scope["app"]
        reglages = application.state.settings
        if not reglages.limite_ip_active:
            await self.app(scope, receive, send)
            return
        # Toutes les lignes de l'en-tête, jointes comme le ferait un proxy : une ligne fournie par le client ne doit pas
        # décaler le rang de confiance.
        entetes = ",".join(v.decode("latin-1") for k, v in scope["headers"] if k == b"x-forwarded-for")
        ip = service.extraire_ip(entetes, reglages.proxy_rang_ip)
        if ip is None and reglages.est_production:
            # Production : l'adresse du proxy de confiance est toujours présente. Illisible = requête hors proxy : refusée
            # (400) plutôt que mutualisée dans un compteur global unique partagé par tous les étudiants.
            journal.warning("Requête sans adresse IP du proxy de confiance : refusée")
            reponse = reponse_erreur(400, "REQUETE_INVALIDE", "Requête invalide.")
            await reponse(scope, receive, send)
            return
        try:
            await service.appliquer_limite(
                application.state.pool,
                "ip",
                ip,
                reglages.limite_ip_par_minute,
                FENETRE_SECONDES,
                reglages.sel_ip,
                "limite_ip",
            )
        except ErreurApplicative as exc:
            reponse = reponse_erreur(exc.statut, exc.code, exc.message, exc.retry_after)
            await reponse(scope, receive, send)
            return
        await self.app(scope, receive, send)
