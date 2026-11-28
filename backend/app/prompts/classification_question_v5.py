"""Prompt de classification et de réécriture d'une question, version 5 (complément hors des cours, story 9.2).

Successeur de `classification_question_v4`, conservée et inchangée : même texte et mêmes assainissements, plus les deux booléens
obligatoires `propre_a_la_classe` et `besoin_web`, décidés dans le même appel que le classement. Servie seulement quand
l'interrupteur `TUTEUR_COMPLEMENT` est allumé ; `intention` n'a alors d'effet que si `TUTEUR_CONVERSATION` l'est aussi.
"""

from collections.abc import Mapping, Sequence

from app.prompts import classification_question_v4
from app.prompts.classification_question_v1 import LONGUEUR_MAX_QUESTION_AUTONOME, NIVEAU_MAX  # noqa: F401
from app.prompts.classification_question_v3 import DOCUMENTS_MAX, assainir_nom, assainir_titre, message_utilisateur  # noqa: F401
from app.prompts.reponse_v1 import DEBUT_BLOC, FIN_BLOC

VERSION = "classification_question_v5"

INTENTIONS_SORTIE = classification_question_v4.INTENTIONS_SORTIE

_SCHEMA_V4 = classification_question_v4.SCHEMA_SORTIE

SCHEMA_SORTIE = {
    "type": "object",
    "properties": {
        **_SCHEMA_V4["properties"],
        "propre_a_la_classe": {"type": "boolean"},
        "besoin_web": {"type": "boolean"},
    },
    "required": [*_SCHEMA_V4["required"], "propre_a_la_classe", "besoin_web"],
    "additionalProperties": False,
}

_SECTION_INDICATIONS = """\
Nature de la demande
- propre_a_la_classe et besoin_web ne changent ni la catégorie, ni le niveau, ni l'intention.
- propre_a_la_classe : true seulement si la réponse ne peut venir que de cette classe : consignes d'un travail, barème, dates (rendu, examen, séance), contenu d'un document de la classe, propos de l'enseignant. Exemples : « quel est le barème du projet ? », « quand faut-il rendre le TP ? », « que demande l'exercice 2 du TD ? », « qu'a dit le professeur sur l'examen ? ». Une notion générale, même étudiée en classe, donne false : « c'est quoi une classe en programmation ? », « comment fonctionne TCP ? ».
- besoin_web : true seulement si l'étudiant demande une information récente (actualité, dernière version, situation d'aujourd'hui) ou une source en ligne (lien, site, article, recherche sur le web). Exemples : « quelle est la dernière version de Python ? », « donne-moi un site pour approfondir ». Une définition ou une explication d'une notion stable donne false.

"""

_TITRE_REECRITURE = "Réécriture de la question\n"
_SORTIE_V4 = '"intention": "question"}}'
_SORTIE_V5 = '"intention": "question", "propre_a_la_classe": false, "besoin_web": false}}'

_MODELE_SYSTEME = (
    classification_question_v4._MODELE_SYSTEME.replace(
        "Vous accomplissez trois tâches : classer la question, dire son intention, puis la réécrire en question autonome.",
        "Vous accomplissez quatre tâches : classer la question, dire son intention, dire la nature de la demande, puis la réécrire en question autonome.",
    )
    .replace(_TITRE_REECRITURE, _SECTION_INDICATIONS + _TITRE_REECRITURE)
    .replace(_SORTIE_V4, _SORTIE_V5)
)


def systeme(
    categories: Mapping[str, str],
    domaines_sujet_sensible: tuple[str, ...],
    contenus_inacceptables: tuple[tuple[str, str], ...] = (),
    exceptions: tuple[str, ...] = (),
    matieres: Sequence[str] = (),
    documents: Sequence[str] = (),
) -> str:
    """Message système : mêmes paramètres et mêmes assainissements que `classification_question_v4.systeme`."""
    lignes = "\n".join(f"  - {nom} : {description.strip()}" for nom, description in categories.items())
    domaines = ", ".join(domaines_sujet_sensible) if domaines_sujet_sensible else "aucun"
    propres = [assainir_nom(m) for m in matieres if m]
    noms = ", ".join([p for p in propres if p][:50]) or "non précisées"
    titres = ", ".join([t for t in (assainir_titre(d) for d in documents if isinstance(d, str)) if t][:DOCUMENTS_MAX]) or "non précisés"
    contenus = ""
    if contenus_inacceptables:
        contenus = (
            "- Contenus à classer contenu_inacceptable : "
            + " ; ".join(f"{nom} ({description.strip()})" for nom, description in contenus_inacceptables)
            + ".\n"
        )
    if exceptions:
        contenus += "- Ne classez jamais contenu_inacceptable : " + " ; ".join(e.strip() for e in exceptions) + ".\n"
    return _MODELE_SYSTEME.format(
        categories=lignes, domaines=domaines, contenus=contenus, matieres=noms, documents=titres, debut=DEBUT_BLOC, fin=FIN_BLOC
    )
