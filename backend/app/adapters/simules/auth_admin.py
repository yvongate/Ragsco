"""Simulateur du port `AuthAdmin` (stories 6.3 et 8.1) : enregistre les révocations et les suppressions ; peut échouer ; échoue si un
bannissement est tenté (un compte désactivé n'est jamais banni côté Supabase)."""

import uuid


class FauxAuthAdmin:
    """`echec` : exception levée à `revoquer_sessions`. `echec_suppression` : exception levée à `supprimer_utilisateur` (une liste
    d'exceptions est consommée une par appel ; `None` ou liste vide : succès). `suppressions` garde chaque appel (y compris les rejeux) ;
    `utilisateurs_supprimes` l'ensemble des utilisateurs réellement supprimés (idempotent). `apres_suppression` : rappel appelé après une
    suppression réussie (par exemple pour révoquer le jeton d'un faux `SessionAuth`)."""

    def __init__(self, echec: Exception | None = None) -> None:
        self.echec = echec
        self.echec_suppression: Exception | list[Exception | None] | None = None
        self.revocations: list[uuid.UUID] = []
        self.suppressions: list[uuid.UUID] = []
        self.utilisateurs_supprimes: set[uuid.UUID] = set()
        self.apres_suppression = None

    async def revoquer_sessions(self, user_id: uuid.UUID) -> None:
        self.revocations.append(user_id)
        if self.echec is not None:
            raise self.echec

    async def supprimer_utilisateur(self, user_id: uuid.UUID) -> None:
        self.suppressions.append(user_id)
        echec = self.echec_suppression
        if isinstance(echec, list):
            echec = echec.pop(0) if echec else None
        if echec is not None:
            raise echec
        self.utilisateurs_supprimes.add(user_id)
        if self.apres_suppression is not None:
            self.apres_suppression(user_id)

    async def ban(self, *args, **kwargs):  # jamais appelé : un compte désactivé n'est pas banni côté Supabase
        raise AssertionError("bannissement interdit")

    bannir = ban_user = ban
