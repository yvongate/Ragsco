"""Exercice apporté par l'étudiant (story 9.4, interrupteur `TUTEUR_EXERCICE`, sans effet si `TUTEUR_COMPLEMENT` est éteint) :
limites, phrases fixes et énoncé en cours. Fonctions pures, sans entrée-sortie.

L'énoncé en cours est le dernier message `est_enonce` de la Session jusqu'à la question traitée. `resoudre` est la règle UNIQUE
d'intention, partagée par le service (envoi, relance, régénération) et par les rejeux d'évaluation.
"""

from dataclasses import dataclass

from app.ports.llm_client import INTENTIONS_EXERCICE

LONGUEUR_MAX_ORDINAIRE = 2000  # miroir de `sessions.service.LONGUEUR_MAX_QUESTION`
LONGUEUR_MAX_EXERCICE = 12000  # énoncé ou demande sur un énoncé
EXTRAIT_ENONCE = 2000  # caractères de l'énoncé en cours montrés à la classification
RECHERCHE_MAX = 2000  # caractères au plus pour la recherche, le reclassement et la notation
# La neutralisation (NFKC, mentions de retrait) peut allonger un texte de 12 000 caractères : il ne doit pas être coupé pour autant.
PLAFOND_NEUTRALISE = 2 * LONGUEUR_MAX_EXERCICE

PHRASE_VERIFICATION = "Cette solution peut contenir des erreurs et ne remplace pas la correction de votre enseignant."
PHRASE_COUPURE = "La réponse a été coupée car elle était trop longue. Demandez la suite."


@dataclass(frozen=True)
class EtatEnonce:
    """Lu en base, interrupteur actif seulement : `precedent` est le dernier énoncé AVANT la question traitée ; `est_enonce` dit
    si la question traitée est elle-même enregistrée comme énoncé (relance, régénération)."""

    precedent: str | None = None
    est_enonce: bool = False


def resoudre(intention: str, question: str, etat: EtatEnonce, *, nouveau: bool = True) -> tuple[str, str | None]:
    """`(intention retenue, énoncé en cours)` ; énoncé `None` hors de la voie exercice. `nouveau` : message pas encore écrit.

    Une question déjà écrite garde ce qui est enregistré (le classement refait ne la change pas) : marquée énoncé, elle reste
    `exercice` ; sinon elle ne devient jamais un énoncé, et un message long, accepté à l'envoi, reste une demande sur l'énoncé.
    `suite_exercice` sans énoncé en cours vaut `question`."""
    if etat.est_enonce:
        return "exercice", question
    if intention == "exercice":
        if nouveau:
            return "exercice", question
        intention = "suite_exercice"
    if not nouveau and len(question) > LONGUEUR_MAX_ORDINAIRE and intention not in INTENTIONS_EXERCICE:
        intention = "suite_exercice"
    if intention == "suite_exercice":
        return ("suite_exercice", etat.precedent) if etat.precedent else ("question", None)
    return intention, None


def trop_longue_hors_exercice(intention: str, question: str) -> bool:
    """Après le classement : plus de 2 000 caractères sans être un énoncé ni une demande sur l'énoncé en cours."""
    return len(question.strip()) > LONGUEUR_MAX_ORDINAIRE and intention not in INTENTIONS_EXERCICE
