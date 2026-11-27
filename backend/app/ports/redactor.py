"""Port `Redactor` : retire d'un texte les données personnelles avant tout envoi à un service externe (story 3.11, AR-33).

Seul le texte rédigé sort du serveur ; le texte d'origine n'est jamais transmis ni journalisé. Implémentation
déterministe (aucun appel de modèle) dans `app/adapters/redactor_deterministe.py`.
"""

from typing import Protocol


class Redactor(Protocol):
    def rediger(self, texte: str) -> str:
        """Texte sans adresse e-mail, numéro de téléphone ni longue suite de chiffres (supprimés, blancs normalisés).
        Peut renvoyer une chaîne vide : l'appelant ne contacte alors aucun service."""
        ...
