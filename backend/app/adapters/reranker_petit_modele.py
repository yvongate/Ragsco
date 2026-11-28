"""Adaptateur du port `Reranker` sur le petit modèle (story 3.7 ; prompt `notation_v2` depuis la story 5.9, `notation_v3` avec le complément de la story 9.2) : réutilise `LLMClient.noter_passages`.

Un seul appel (`MODELE_PETIT`, 15 s par appel, un nouvel essai dans `LLMClient`) note tous les passages. Les passages
sont fournis dans des blocs de données délimités par `chat.blocs.blocs_de_notation` (neutralisation Unicode, texte
tronqué à `plafond_passage`). La sortie est contrôlée ici, en échec fermé : note hors de 0..3, indice inconnu, indice
dupliqué (toutes ses occurrences) ou passage manquant = 0 ; une sortie entièrement non conforme (`SortieNonConforme`
après le nouvel essai) = 0 pour tous les passages. Seule l'indisponibilité du petit modèle lève
`RerankerIndisponible` (`RerankerQuotaEpuise` quand le crédit du fournisseur est épuisé). Aucun texte de question ou de
passage n'est journalisé.
"""

import logging
from collections import Counter
from collections.abc import Sequence

from app.modules.chat.blocs import blocs_de_notation
from app.ports.llm_client import LLMClient, LLMIndisponible, LLMQuotaEpuise, SortieNonConforme
from app.ports.reranker import RerankerIndisponible, RerankerQuotaEpuise
from app.ports.retriever import PassageTrouve
from app.prompts import notation_v2, notation_v3

journal = logging.getLogger("app.chat")


def notes_valides(brutes: Sequence[tuple[int, int]], nombre: int) -> list[int]:
    """Notes de `nombre` passages (indices de 1 à `nombre`) depuis les couples `(indice, note)` lus ; tout couple
    invalide, dupliqué ou manquant donne 0 (jamais d'échec ouvert)."""
    comptes = Counter(indice for indice, _ in brutes)
    notes = [0] * nombre
    for indice, note in brutes:
        if 1 <= indice <= nombre and comptes[indice] == 1 and notation_v2.NOTE_MIN <= note <= notation_v2.NOTE_MAX:
            notes[indice - 1] = note
    return notes


class RerankerPetitModele:
    def __init__(self, llm: LLMClient, plafond_passage: int = 2000, avec_complement: bool = False) -> None:
        self._prompt = notation_v3 if avec_complement else notation_v2  # story 9.2 : interrupteur du complément
        self._llm = llm
        self._plafond_passage = plafond_passage

    async def noter(self, question: str, passages: Sequence[PassageTrouve]) -> list[int]:
        if not passages:
            return []
        utilisateur = self._prompt.message_utilisateur(
            blocs_de_notation(question, passages, plafond_passage=self._plafond_passage)
        )
        try:
            brutes = await self._llm.noter_passages(self._prompt.SYSTEME, utilisateur, len(passages))
        except SortieNonConforme:
            journal.warning("Notation des passages : sortie non conforme, tous les passages comptent pour 0")
            return [0] * len(passages)
        except LLMQuotaEpuise:  # crédit épuisé : l'information traverse l'adaptateur (code `IA_CREDIT_EPUISE`)
            journal.warning("Notation des passages impossible : crédit du fournisseur d'IA épuisé")
            raise RerankerQuotaEpuise("Crédit du fournisseur épuisé") from None
        except LLMIndisponible as exc:  # dont LLMRefusDefinitif
            journal.warning("Notation des passages impossible : %s", type(exc).__name__)
            raise RerankerIndisponible("Petit modèle indisponible") from None
        return notes_valides(brutes, len(passages))
