"use client";

import { DialogueConfirmation } from "@/components/documents/dialogue-confirmation";
import { useEtatEnvoi } from "@/components/chat/use-envoi";
import { TEXTES_PII, messagePourCode } from "@/lib/messages";
import { annulerConfirmationPii, confirmerEnvoiPii } from "@/lib/sessions/envoi";

/**
 * Dialogue léger de confirmation d'envoi (story 5.4, `422 PII_CONFIRMATION_REQUISE`) : centré sur ordinateur, feuille du bas sous
 * 821 px (`DialogueConfirmation`). « Modifier » (premier bouton, focus par défaut) ferme sans rien envoyer ; « Envoyer quand même »
 * (action principale unique) renvoie la MÊME question avec le même identifiant et `pii_confirmee` ; Échap équivaut à « Modifier » (pile
 * des couches, UX-DR66) ; focus piégé. La question est dans le compositeur (`texte`) pendant le dialogue ; elle en est retirée à
 * l'envoi confirmé. `apres` : place le focus dans le compositeur (champ, ou bouton Stop si la génération a démarré) : aucun déclencheur
 * propre, donc aucun focus restauré sur un élément démonté. Aucune ligne n'est enregistrée tant que l'envoi n'est pas confirmé.
 */
export function DialoguePii({
  sessionId,
  texte,
  changer,
  apres,
}: {
  /** Session de la vue ; nul pour l'Accueil (Session créée, question non acceptée). */
  sessionId: string | null;
  /** Saisie actuelle du compositeur. */
  texte: string;
  changer: (valeur: string) => void;
  apres: () => void;
}) {
  const etat = useEtatEnvoi();
  const confirmation =
    etat.confirmationPii !== null && etat.confirmationPii.sessionId === (sessionId ?? etat.sessionEnAttente) ? etat.confirmationPii : null;
  if (confirmation === null) return null;

  const modifier = () => {
    annulerConfirmationPii(confirmation.cle);
    apres();
  };
  const envoyerQuandMeme = () => {
    const resultat = confirmerEnvoiPii(confirmation.cle);
    if (resultat.ok && texte.trim() === resultat.question.trim()) changer(""); // la question part : le compositeur est vidé
    apres();
  };

  return (
    <DialogueConfirmation
      titre={TEXTES_PII.titre}
      texte={messagePourCode("PII_CONFIRMATION_REQUISE")}
      libelleAction={TEXTES_PII.envoyerQuandMeme}
      libelleAnnuler={TEXTES_PII.modifier}
      fermerSurVoile
      surConfirmer={envoyerQuandMeme}
      surAnnuler={modifier}
    />
  );
}
