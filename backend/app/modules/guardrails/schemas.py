"""Valeurs du module `guardrails` (aucune entrée ni sortie HTTP : le module n'a pas de routeur)."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ResultatComptage:
    """Issue d'un incrément du compteur de débit : `autorise` (`n` <= limite), `n` (valeur après l'incrément) et
    `retry_after` (secondes jusqu'à la fin de la fenêtre fixe, au moins 1). `premier_depassement` : l'incrément vient de
    franchir la limite (`n == limite + 1`) : c'est le seul moment où un événement est journalisé pour la fenêtre."""

    autorise: bool
    n: int
    retry_after: int
    premier_depassement: bool
