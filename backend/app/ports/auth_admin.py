"""Port `AuthAdmin` (story 6.3) : opérations d'administration de Supabase Auth avec la clé de service (AR-20).

Seul le module `admin` l'utilise. Volontairement SANS méthode de bannissement : un compte désactivé n'est jamais banni côté
Supabase (il se reconnecte, atteint `POST /api/v1/me`, reçoit `403 COMPTE_DESACTIVE` et voit « Accès refusé »). La story 8.1
ajoute `supprimer_utilisateur(user_id)` (suppression de compte, module `auth` seul) ; l'adaptateur simulé suit la même interface.
"""

import uuid
from typing import Protocol


class AuthAdmin(Protocol):
    async def revoquer_sessions(self, user_id: uuid.UUID) -> None:
        """Révoque les sessions Supabase du compte. Lève une exception en cas d'échec (l'appelant la journalise sans rien
        annuler : `profils.actif` fait foi à chaque requête)."""
        ...

    async def supprimer_utilisateur(self, user_id: uuid.UUID) -> None:
        """Supprime l'utilisateur d'authentification (ses jetons cessent d'être valides). Idempotent : un utilisateur déjà absent
        est un succès. Lève une exception en cas d'échec ou de dépassement du délai (l'appelant répond `503 AUTH_INDISPONIBLE` ;
        les données applicatives sont alors déjà effacées et un nouvel appel termine l'étape)."""
        ...
