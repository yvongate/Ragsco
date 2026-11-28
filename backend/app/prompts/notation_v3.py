"""Prompt de notation des passages, version 3 (complément hors des cours, story 9.2).

Successeur de `notation_v2` (conservée et inchangée) : même texte, même sortie, même échelle, plus une règle pour les demandes de
définition : un passage qui utilise la notion sans la définir est noté 2 au plus (la décision n'est donc pas `cours` sur ce seul
passage, et la génération peut compléter). Servie seulement quand l'interrupteur `TUTEUR_COMPLEMENT` est allumé.
"""

from app.prompts import notation_v2
from app.prompts.reponse_v1 import DEBUT_BLOC, FIN_BLOC

VERSION = "notation_v3"

NOTE_MIN = notation_v2.NOTE_MIN
NOTE_MAX = notation_v2.NOTE_MAX
SCHEMA_SORTIE = notation_v2.SCHEMA_SORTIE

_TITRE_CONSIGNES = "Consignes de notation\n"
_REGLE_DEFINITION = (
    "- Quand la question demande la définition d'une notion (par exemple « c'est quoi une classe ? »), un passage qui utilise "
    "cette notion sans la définir est noté 2 au plus, même s'il en donne un exemple : la note 3 est réservée à un passage qui "
    "la définit.\n"
)

_MODELE_SYSTEME = notation_v2._MODELE_SYSTEME.replace(_TITRE_CONSIGNES, _TITRE_CONSIGNES + _REGLE_DEFINITION)

SYSTEME = _MODELE_SYSTEME.format(debut=DEBUT_BLOC, fin=FIN_BLOC)

message_utilisateur = notation_v2.message_utilisateur
