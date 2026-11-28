"""Réponses de conversation préécrites (story 9.1, interrupteur `TUTEUR_CONVERSATION`).

Une salutation, un remerciement ou une demande de présentation reçoit un texte fixe : aucune recherche, aucune génération,
aucune Source, aucun contrôle du fondement. Aucun texte ne vient d'un modèle ; seuls les noms des matières (lus en base,
assainis) complètent la présentation.
"""

from collections.abc import Sequence

from app.prompts.classification_question_v3 import assainir_nom

TEXTE_SALUTATION = "Bonjour. Posez-moi une question sur vos cours : je vous réponds en citant mes sources."
TEXTE_REMERCIEMENT = "Avec plaisir. Si vous avez une autre question sur vos cours, je vous écoute."
TEXTE_PRESENTATION = (
    "Je suis Ragsco, l'assistant de révision de votre classe. Je réponds à vos questions à partir de vos cours et je cite mes sources."
)
MATIERES_MAX = 50

INTENTIONS_CONVERSATION = ("salutation", "remerciement", "presentation")


def reponse_de_conversation(intention: str, matieres: Sequence[str] = ()) -> str:
    """Texte préécrit de l'intention de conversation. `matieres` ne sert qu'à la présentation : noms assainis,
    `MATIERES_MAX` au plus ; aucune matière connue : la phrase des matières est omise."""
    if intention == "salutation":
        return TEXTE_SALUTATION
    if intention == "remerciement":
        return TEXTE_REMERCIEMENT
    if intention != "presentation":
        raise ValueError("Intention de conversation inconnue")
    noms = [nom for nom in (assainir_nom(m) for m in matieres if isinstance(m, str)) if nom][:MATIERES_MAX]
    return f"{TEXTE_PRESENTATION} Matières disponibles : {', '.join(noms)}." if noms else TEXTE_PRESENTATION
