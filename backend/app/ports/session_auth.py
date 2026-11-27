"""Port `SessionAuth` : la session du jeton existe-t-elle encore côté fournisseur d'authentification ?

Les routeurs et les services n'appellent jamais Supabase directement : ils passent par ce port
(adaptateur réel dans `app/adapters/`, faux dans les tests).
"""

import enum
from typing import Protocol


class EtatSession(enum.Enum):
    VALIDE = "valide"
    REVOQUEE = "revoquee"
    INDISPONIBLE = "indisponible"


class SessionAuth(Protocol):
    async def verifier(self, jeton: str) -> EtatSession:
        """État de la session liée au jeton ; ne lève jamais d'exception (panne = INDISPONIBLE)."""
        ...
