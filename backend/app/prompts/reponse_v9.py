"""Prompt de génération de la réponse, version 9 (complément hors des cours, story 9.2) : avec images de pages.

`reponse_v8` plus la section « Images de pages » de `reponse_v6`. Employée seulement quand au moins une image de page est jointe à
l'appel ; sans image, le pipeline garde `reponse_v8`.
"""

from app.prompts import reponse_v8
from app.prompts.reponse_v1 import CANARI, DEBUT_BLOC, FIN_BLOC
from app.prompts.reponse_v6 import SECTION_IMAGES

VERSION = "reponse_v9"

_MODELE_SYSTEME = reponse_v8._MODELE_SYSTEME + SECTION_IMAGES

SYSTEME = _MODELE_SYSTEME.format(debut=DEBUT_BLOC, fin=FIN_BLOC, canari=CANARI, marqueur=reponse_v8.MARQUEUR_HORS_COURS)

message_utilisateur = reponse_v8.message_utilisateur
