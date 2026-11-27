"""Prompt de génération de la réponse, version 7 (vision au moment de la réponse, 2026-11-22).

Successeur de `reponse_v4` (passages de cours et résultats extérieurs), conservée et inchangée : même texte, plus la section
« Images de pages » de `reponse_v6`. Employée seulement quand au moins une image de page est jointe à l'appel ; sans image, le
pipeline garde `reponse_v4`. Les images ne montrent que des pages de cours.
"""

from app.prompts import reponse_v4
from app.prompts.reponse_v1 import CANARI, DEBUT_BLOC, FIN_BLOC
from app.prompts.reponse_v6 import SECTION_IMAGES

VERSION = "reponse_v7"

_MODELE_SYSTEME = reponse_v4._MODELE_SYSTEME + SECTION_IMAGES

SYSTEME = _MODELE_SYSTEME.format(debut=DEBUT_BLOC, fin=FIN_BLOC, canari=CANARI)

message_utilisateur = reponse_v4.message_utilisateur
