"""Port `GroundingChecker` (story 5.6, AR-4) : contrôle du fondement d'une Réponse citant les cours.

UN appel du petit modèle juge si chaque affirmation marquée par un marqueur de Source de cours ou de vision est soutenue par
l'Extrait portant ce marqueur. Sortie JSON à schéma strict `{soutenue: bool, marqueurs_non_soutenus: [int]}`. Tolérance zéro :
`soutenue = False` si au moins une affirmation n'est pas soutenue. Échec fermé : toute indisponibilité (délai de 15 s dépassé
après le nouvel essai, quota, panne) ou sortie non conforme lève `FondementIndisponible` ; l'appelant retire alors la Réponse
avec le motif `verification_indisponible`, jamais d'affichage « vérifié » par défaut (AD-39). Les affirmations marquées par une
Source web ne sont pas jugées ici. Aucun texte de Réponse ni d'Extrait dans un message d'erreur ou un journal.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from app.ports.llm_client import ImagePage


PLAFOND_REPONSE = 12000  # caractères : au-delà, la Réponse n'est pas jugée (motif `reponse_trop_longue`)


class FondementIndisponible(Exception):
    """Contrôle impossible (petit modèle indisponible, délai, sortie non conforme) : échec fermé, la Réponse est retirée."""


@dataclass(frozen=True)
class ExtraitCite:
    """Preuve d'une Source de cours ou de vision citée : `ordre` est le marqueur `[n]` de la Réponse, `texte` l'Extrait affiché
    à l'Étudiant (ou le passage entier selon `fondement.perimetre`)."""

    ordre: int
    texte: str


@dataclass(frozen=True)
class VerdictFondement:
    soutenue: bool
    marqueurs_non_soutenus: tuple[int, ...] = ()


class GroundingChecker(Protocol):
    async def verifier(
        self, reponse: str, extraits: Sequence[ExtraitCite], images: Sequence[ImagePage] = (), question: str = ""
    ) -> VerdictFondement:
        """Verdict sur `reponse` (texte avec ses marqueurs `[n]`) au regard des `extraits` (au moins un), des `images` de
        pages jointes à la génération (mêmes numéros, facultatives) et de la `question` de recherche (réécrite, jamais
        l'historique ni le résumé ; ses données et un calcul exact qui leur applique la méthode d'un extrait sont soutenus).
        Lève `FondementIndisponible` (échec fermé) ; ne lève rien d'autre."""
        ...
