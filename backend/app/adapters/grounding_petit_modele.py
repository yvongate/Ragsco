"""Adaptateur du port `GroundingChecker` sur le petit modèle (story 5.6) : réutilise `LLMClient.verifier_fondement`.

UN appel (`MODELE_PETIT`, 15 s par appel, un nouvel essai dans `LLMClient`). La question de recherche, la Réponse et les Extraits sont injectés dans des
blocs de données délimités par `chat.blocs.blocs_de_fondement` (neutralisation Unicode, plafond par élément). Échec fermé : toute
indisponibilité du petit modèle (délai, quota, panne), toute sortie non conforme (hors schéma, marqueur inconnu) ou toute Réponse
plus longue que le plafond (jamais jugée sur un texte tronqué) lève `FondementIndisponible`. Aucun texte de question, de Réponse
ni d'Extrait n'est journalisé.
"""

import logging
from collections.abc import Sequence

from app.modules.chat.blocs import blocs_de_fondement
from app.ports.grounding_checker import PLAFOND_REPONSE, ExtraitCite, FondementIndisponible, VerdictFondement
from app.ports.llm_client import ErreurLLM, ImagePage, LLMClient
from app.prompts import fondement_v4

journal = logging.getLogger("app.chat")

PLAFOND_EXTRAIT = 2000  # caractères d'un Extrait (le périmètre `passage` va jusqu'au plafond du passage injecté)


class GroundingPetitModele:
    def __init__(
        self, llm: LLMClient, plafond_reponse: int = PLAFOND_REPONSE, plafond_extrait: int = PLAFOND_EXTRAIT
    ) -> None:
        self._llm = llm
        self._plafond_reponse = plafond_reponse
        self._plafond_extrait = plafond_extrait

    async def verifier(
        self, reponse: str, extraits: Sequence[ExtraitCite], images: Sequence[ImagePage] = (), question: str = ""
    ) -> VerdictFondement:
        if not extraits or len(reponse) > self._plafond_reponse:
            journal.warning("Contrôle du fondement impossible : entrée hors limites")
            raise FondementIndisponible("Entrée hors limites")
        # `fondement_v4` dans tous les cas : sans image, `SYSTEME` (aussi pour le nouvel essai sans image) ; avec images,
        # `SYSTEME_IMAGES` et les mêmes images que la génération. La question de recherche a son propre bloc non fiable.
        systeme = fondement_v4.SYSTEME_IMAGES if images else fondement_v4.SYSTEME
        supplement = {"images": tuple(images)} if images else {}
        utilisateur = fondement_v4.message_utilisateur(
            blocs_de_fondement(
                reponse,
                [(e.ordre, e.texte) for e in extraits],
                plafond_reponse=self._plafond_reponse,
                plafond_extrait=self._plafond_extrait,
                question=question,
            )
        )
        try:
            soutenue, marqueurs = await self._llm.verifier_fondement(
                systeme, utilisateur, [e.ordre for e in extraits], **supplement
            )
        except ErreurLLM as exc:  # LLMIndisponible (dont quota, refus définitif) et SortieNonConforme
            journal.warning("Contrôle du fondement impossible : %s", type(exc).__name__)
            raise FondementIndisponible("Petit modèle indisponible ou sortie non conforme") from None
        except Exception as exc:  # adaptateur défaillant : jamais d'échec ouvert
            journal.warning("Contrôle du fondement en échec : %s", type(exc).__name__)
            raise FondementIndisponible("Contrôle en échec") from None
        return VerdictFondement(soutenue, tuple(marqueurs))
