"""Faux du port `SessionAuth` pour les tests : session valide, révoquée ou indisponible."""

from app.ports.session_auth import EtatSession


class FauxSessionAuth:
    """`etat` s'applique par défaut ; `par_jeton` le surcharge pour un jeton donné.

    `appels` compte les vérifications (pour prouver qu'une requête n'a pas atteint la session).
    """

    def __init__(self, etat: EtatSession = EtatSession.VALIDE) -> None:
        self.etat = etat
        self.par_jeton: dict[str, EtatSession] = {}
        self.appels = 0

    async def verifier(self, jeton: str) -> EtatSession:
        self.appels += 1
        return self.par_jeton.get(jeton, self.etat)
