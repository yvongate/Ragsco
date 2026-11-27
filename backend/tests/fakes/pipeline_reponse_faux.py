"""Faux du port `PipelineReponse` pour les tests : événements fixes, délai, panne et point d'observation injectables."""

import asyncio
from collections.abc import AsyncIterator, Callable

from app.ports.llm_client import Classification
from app.ports.pipeline_reponse import ContexteSession, DemandeReponse, EvenementSSE


def evenements_simples(*jetons: str) -> list[EvenementSSE]:
    return [EvenementSSE("jeton", {"texte": j}) for j in jetons] + [EvenementSSE("fin", {})]


class PipelineFaux:
    """`appels` garde chaque `DemandeReponse` ; `avant` est appelé au début de l'exécution (le flux est déjà
    ouvert : la base est observable) ; `delai` attend avant chaque événement ; `panne` est levée après les événements."""

    def __init__(
        self,
        evenements: list[EvenementSSE] | None = None,
        delai: float = 0.0,
        panne: Exception | None = None,
        avant: Callable[[DemandeReponse], None] | None = None,
    ) -> None:
        self.evenements = evenements_simples("Bonjour", " monde") if evenements is None else evenements
        self.delai = delai
        self.panne = panne
        self.avant = avant
        self.appels: list[DemandeReponse] = []
        # Classification et réécriture (stories 3.6 et 5.1) : `panne_reecriture` est levée, `avant_reecriture` observe la base
        # avant l'appel ; `classification` (`ok`, niveau 0 par défaut) fixe la catégorie, le niveau et `sujet_sensible`.
        self.appels_reecriture: list[tuple[str, ContexteSession]] = []
        self.question_autonome = "Question autonome simulée."
        self.classification: Classification | None = None
        self.panne_reecriture: Exception | None = None
        self.avant_reecriture: Callable[[], None] | None = None

    async def classer(self, question: str, contexte: ContexteSession, **_options) -> Classification:
        self.appels_reecriture.append((question, contexte))
        if self.avant_reecriture is not None:
            self.avant_reecriture()
        if self.panne_reecriture is not None:
            raise self.panne_reecriture
        if self.classification is not None:
            return self.classification
        return Classification("ok", 0, False, self.question_autonome)

    async def executer(self, demande: DemandeReponse) -> AsyncIterator[EvenementSSE]:
        self.appels.append(demande)
        if self.avant is not None:
            self.avant(demande)
        for evenement in self.evenements:
            if self.delai:
                await asyncio.sleep(self.delai)
            yield evenement
        if self.panne is not None:
            raise self.panne
