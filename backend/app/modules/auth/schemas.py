import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


ModeAffichage = Literal["clair", "sombre", "systeme"]


class ProfilReponse(BaseModel):
    id: uuid.UUID
    email: str
    nom: str | None
    actif: bool
    role: Literal["etudiant", "administrateur"]
    mode_affichage: ModeAffichage
    information_vue: bool
    # Longueur maximale d'un message envoyé (réglage du serveur, pas du profil) : 2 000, et 12 000 quand l'exercice apporté est
    # actif (story 9.4). Ajout compatible : un client qui ne le lit pas garde 2 000.
    # Facultatif dans le contrat (sans `default` publié, pour que les types générés ne l'exigent pas).
    longueur_max_question: int = Field(default=2000, json_schema_extra=lambda schema: schema.pop("default", None))


class ModeAffichageEntree(BaseModel):
    """Corps du PATCH /me : le mode d'affichage est le seul champ accepté."""

    model_config = ConfigDict(extra="forbid")

    mode_affichage: ModeAffichage
