"""Quiz et correction (story 9.6, actif seulement quand `TUTEUR_AGENT`, `TUTEUR_COMPLEMENT` et `TUTEUR_EXERCICE` sont allumés) :
limites, quiz en cours et règle d'intention. Fonctions pures, sans entrée-sortie ; la voie elle-même est `chat.voie_agent`.

Le quiz en cours est la Réponse `ok` non masquée au dernier message `est_quiz` de la Session jusqu'à la question traitée.
`resoudre_intention` est la règle UNIQUE d'intention des voies de l'exercice et du quiz, partagée par le service (envoi,
relance, régénération) et par les rejeux d'évaluation.
"""

from dataclasses import dataclass

from app.modules.chat.exercice import LONGUEUR_MAX_ORDINAIRE, EtatEnonce, resoudre
from app.ports.llm_client import INTENTIONS_QUIZ

EXTRAIT_QUIZ = 2000  # caractères du quiz en cours montrés à la classification
LONGUEUR_MAX_QUIZ = 12000  # caractères au plus du quiz en cours fourni à la correction


@dataclass(frozen=True)
class EtatQuiz:
    """Lu en base, voie active seulement : `precedent` est le quiz en cours AVANT la question traitée ; `est_quiz` dit si la
    question traitée est elle-même enregistrée comme demande de quiz (relance, régénération)."""

    precedent: str | None = None
    est_quiz: bool = False


def resoudre_intention(
    intention: str, question: str, etat_enonce: EtatEnonce, etat_quiz: EtatQuiz | None = None, *, nouveau: bool = True
) -> tuple[str, str | None, str | None]:
    """`(intention retenue, énoncé en cours, quiz en cours)`. `etat_quiz` `None` : voie du quiz inactive, seule la règle de
    l'exercice (`chat.exercice.resoudre`) s'applique. Le quiz en cours n'est rendu que pour `reponse_quiz`.

    Une question déjà écrite et marquée garde ce qui est enregistré (énoncé ou demande de quiz). Comme pour l'énoncé, une
    relance ou une régénération ne crée jamais de demande de quiz (le message n'est marqué qu'à son écriture) : un classement
    `quiz` y vaut `reponse_quiz`. `reponse_quiz` sans quiz en cours vaut `question`. Un message long, accepté à l'envoi sur la
    voie de l'exercice, le reste."""
    if etat_quiz is not None and not etat_enonce.est_enonce:
        if etat_quiz.est_quiz:
            return "quiz", None, None
        if intention == "quiz" and not nouveau:
            intention = "reponse_quiz"
        if intention == "reponse_quiz" and not etat_quiz.precedent:
            intention = "question"
        if intention in INTENTIONS_QUIZ and (nouveau or len(question) <= LONGUEUR_MAX_ORDINAIRE):
            return intention, None, etat_quiz.precedent if intention == "reponse_quiz" else None
    intention, enonce = resoudre(intention, question, etat_enonce, nouveau=nouveau)
    return intention, enonce, None
