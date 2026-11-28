"""Adaptateurs SIMULÉS du scénario de charge (story 7.11) : authentification et ports avec une latence réglable (1 s par appel par défaut).

Ils ne servent qu'à `app.charge` (application lancée avec `ENV=test_charge` dans le conteneur limité de `python -m evals charge`) et au scénario réduit
des tests. Aucun appel réseau, aucune clé. Comme tout adaptateur de ce paquet, ils sont refusés au démarrage quand `ENV=production`
(`core.deps.refuser_simules_en_production`, AR-60 : aucun contournement d'authentification en production).
"""

import asyncio
import re
import uuid
from collections.abc import AsyncIterator

from app.adapters.simules.embedder import FauxEmbedder
from app.adapters.simules.llm_client import FauxLLMClient
from app.adapters.simules.retriever import FauxRetriever
from app.adapters.simules.web_search import FauxWebSearch
from app.core.jeton import IdentiteJeton, connexion_expiree
from app.ports.session_auth import EtatSession

_RE_JETON = re.compile(r"charge-(\d{1,6})")
ESPACE_NOMS = uuid.UUID("5f0c8c1e-7d1a-4a52-9a0e-0c4d5b1f7a11")
LATENCE_PAR_DEFAUT_S = 1.0


def jeton_de_charge(numero: int) -> str:
    """Jeton du compte simulé `numero` (accepté seulement par `VerificateurJetonCharge`)."""
    return f"charge-{numero}"


def identite_de_charge(numero: int) -> IdentiteJeton:
    return IdentiteJeton(uuid.uuid5(ESPACE_NOMS, str(numero)), f"charge{numero}@exemple.test", f"Compte de charge {numero}", True, "github")


class VerificateurJetonCharge:
    """Remplace `VerificateurJeton` : `charge-<n>` donne un compte déterministe, tout autre jeton est refusé (`CONNEXION_EXPIREE`)."""

    async def verifier(self, jeton: str) -> IdentiteJeton:
        correspondance = _RE_JETON.fullmatch(jeton or "")
        if correspondance is None:
            raise connexion_expiree()
        return identite_de_charge(int(correspondance.group(1)))


class SessionAuthCharge:
    """Remplace `SessionAuth` : toute session est valide."""

    async def verifier(self, jeton: str) -> EtatSession:
        return EtatSession.VALIDE


class _Latence:
    latence_s: float = 0.0

    async def _attendre(self) -> None:
        if self.latence_s > 0:
            await asyncio.sleep(self.latence_s)


class LLMCharge(_Latence, FauxLLMClient):
    """Petit modèle et modèle principal simulés : une latence par appel (classification, notation, contrôle du fondement, résumé, premier jeton)."""

    def __init__(self, latence_s: float = LATENCE_PAR_DEFAUT_S) -> None:
        FauxLLMClient.__init__(self)
        self.latence_s = latence_s

    async def classer_question(self, systeme, utilisateur, valider, **options):
        await self._attendre()
        return await FauxLLMClient.classer_question(self, systeme, utilisateur, valider, **options)

    async def appeler_avec_outils(self, messages, outils, max_tokens, **options):
        await self._attendre()
        return await FauxLLMClient.appeler_avec_outils(self, messages, outils, max_tokens, **options)

    async def noter_passages(self, systeme, utilisateur, nombre):
        await self._attendre()
        return await FauxLLMClient.noter_passages(self, systeme, utilisateur, nombre)

    async def verifier_fondement(self, systeme, utilisateur, ordres, images=None):
        await self._attendre()
        return await FauxLLMClient.verifier_fondement(self, systeme, utilisateur, ordres, images)

    async def resumer_session(self, systeme, utilisateur, valider):
        await self._attendre()
        return await FauxLLMClient.resumer_session(self, systeme, utilisateur, valider)

    async def generer_flux(self, systeme: str, utilisateur: str, max_tokens: int | None = None, images=None) -> AsyncIterator:
        await self._attendre()
        async for fragment in FauxLLMClient.generer_flux(self, systeme, utilisateur, max_tokens, images):
            yield fragment


class EmbedderCharge(_Latence, FauxEmbedder):
    def __init__(self, latence_s: float = LATENCE_PAR_DEFAUT_S) -> None:
        FauxEmbedder.__init__(self)
        self.latence_s = latence_s

    async def vectoriser(self, textes):
        await self._attendre()
        return await FauxEmbedder.vectoriser(self, textes)


class RetrieverCharge(_Latence, FauxRetriever):
    def __init__(self, latence_s: float = LATENCE_PAR_DEFAUT_S) -> None:
        FauxRetriever.__init__(self)
        self.latence_s = latence_s

    async def rechercher(self, texte, embedding, limite=20):
        await self._attendre()
        return await FauxRetriever.rechercher(self, texte, embedding, limite)


class WebSearchCharge(_Latence, FauxWebSearch):
    def __init__(self, latence_s: float = LATENCE_PAR_DEFAUT_S) -> None:
        FauxWebSearch.__init__(self)
        self.latence_s = latence_s

    async def rechercher(self, requete, nombre=5):
        await self._attendre()
        return await FauxWebSearch.rechercher(self, requete, nombre)
