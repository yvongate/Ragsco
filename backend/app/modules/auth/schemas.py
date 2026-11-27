import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict


ModeAffichage = Literal["clair", "sombre", "systeme"]


class ProfilReponse(BaseModel):
    id: uuid.UUID
    email: str
    nom: str | None
    actif: bool
    role: Literal["etudiant", "administrateur"]
    mode_affichage: ModeAffichage
    information_vue: bool


class ModeAffichageEntree(BaseModel):
    """Corps du PATCH /me : le mode d'affichage est le seul champ accepté."""

    model_config = ConfigDict(extra="forbid")

    mode_affichage: ModeAffichage
