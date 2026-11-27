import { messagePourCode } from "./erreurs";

// Textes français de la suppression d'un Document (story 2.8). Les messages d'erreur sont indexés par
// code : jamais le `message` du serveur. Vouvoiement, sans « ! » ni emoji.

export const TEXTES_SUPPRESSION = {
  action: "Supprimer",
  actionPour: (nom: string) => `Supprimer : ${nom}`,
  dialogueTitre: "Supprimer ce document ?",
  dialogueTexte: "Le fichier et son index seront retirés ; cette action est irréversible.",
  dialogueAction: "Supprimer",
  supprime: "Document supprimé",
} as const;

export const MESSAGES_SUPPRESSION = {
  DOCUMENT_INTROUVABLE: "Ce document n'existe plus.",
  DOCUMENT_EN_SUPPRESSION: "Ce document est déjà en cours de suppression.",
} as const;

export function messagePourSuppression(code: string | undefined): string {
  return code !== undefined && Object.hasOwn(MESSAGES_SUPPRESSION, code)
    ? MESSAGES_SUPPRESSION[code as keyof typeof MESSAGES_SUPPRESSION]
    : messagePourCode(code);
}
