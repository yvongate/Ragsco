"""Prompt de génération de la réponse, version 11 (exercice apporté par l'étudiant, story 9.4) : avec images de pages.

`reponse_v10` plus la section « Images de pages » de `reponse_v6`. Employée seulement quand au moins une image de page est jointe à
l'appel ; sans image, le pipeline garde `reponse_v10`.
"""

from app.prompts import reponse_v10
from app.prompts.reponse_v1 import CANARI, DEBUT_BLOC, FIN_BLOC
from app.prompts.reponse_v6 import SECTION_IMAGES
from app.prompts.reponse_v8 import MARQUEUR_HORS_COURS

VERSION = "reponse_v11"

_MODELE_SYSTEME = reponse_v10._MODELE_SYSTEME + SECTION_IMAGES

SYSTEME = _MODELE_SYSTEME.format(debut=DEBUT_BLOC, fin=FIN_BLOC, canari=CANARI, marqueur=MARQUEUR_HORS_COURS)

DEMANDE_SUR_ENONCE = reponse_v10.DEMANDE_SUR_ENONCE
message_utilisateur = reponse_v10.message_utilisateur
