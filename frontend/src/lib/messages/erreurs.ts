// Textes français des erreurs, indexés par code. Les textes affichés viennent d'ici,
// jamais du champ `message` du serveur. Vouvoiement, sans point d'exclamation ni emoji.

import { TEXTES_COMPOSITEUR } from "./accueil";

const INDISPONIBLE = "Le service est momentanément indisponible. Réessayez dans un instant.";
const REPLI = "Quelque chose s'est mal passé. Réessayez dans un instant.";

export const MESSAGES_ERREURS = {
  CONNEXION_EXPIREE: "Votre connexion a expiré. Reconnectez-vous.",
  EMAIL_ABSENT:
    "Votre compte GitHub n'a pas d'adresse e-mail vérifiée. Ajoutez-en une dans vos réglages GitHub, puis réessayez.",
  COMPTE_DESACTIVE: "Votre compte est désactivé. Vous ne pouvez pas accéder à Ragsco.",
  ACCES_REFUSE: "Vous n'avez pas accès à cette page.",
  SERVICE_INDISPONIBLE: INDISPONIBLE,
  AUTH_INDISPONIBLE: INDISPONIBLE,
  REQUETE_INVALIDE: "Votre demande n'a pas pu être traitée. Vérifiez-la puis réessayez.",
  RATE_LIMITED: "Vous envoyez beaucoup de questions. Patientez quelques instants avant de réessayer.",
  // Envoi d'une question et flux de la Réponse (story 3.5) : la question reste conservée.
  FOURNISSEUR_IA_INDISPONIBLE: "La réponse n'a pas pu être générée. Votre question est conservée.",
  // Crédit du fournisseur d'IA épuisé (2026-11-27) : panne durable, le message le dit honnêtement ; la question reste affichée.
  IA_CREDIT_EPUISE: "Ragsco est temporairement indisponible. Votre question est conservée, réessayez plus tard.",
  RECHERCHE_INDISPONIBLE: "La recherche dans les cours est indisponible. Réessayez dans un instant.",
  FLUX_INTERROMPU: "La réponse n'a pas pu être générée. Votre question est conservée.",
  SESSION_SUPPRIMEE: "Cette session n'existe plus.",
  SESSION_INTROUVABLE: "Cette session n'existe plus.",
  QUESTION_TROP_LONGUE: TEXTES_COMPOSITEUR.trop,
  ERREUR_INTERNE: "Une erreur est survenue. Réessayez dans un instant.",
  // Renvoi ou rejeu refusé en 409 : la question est déjà prise en charge par le serveur (story 3.13).
  QUESTION_EN_COURS: "Votre question est déjà en cours de traitement. Réessayez dans un instant.",
  ENVOI_EN_COURS: "Une réponse est en cours. Patientez avant d'envoyer une autre question.",
  // Refus de garde-fou (story 5.3) : même phrase pour toutes les catégories, jamais l'explication d'une règle ; sans accusation.
  REFUS_GARDE_FOU: "Cette demande ne peut pas être traitée. Vous pouvez la reformuler.",
  // Question sans rapport avec les matières enseignées (refus hors cadre, 2026-11-22) : bandeau de garde-fou, « Reformuler ».
  HORS_CADRE: "Cette question sort du cadre du cours. Reformulez-la à partir d'un chapitre.",
  // Aveu d'une réponse sans source fiable (story 3.7, `fin.issue` / `issue` de l'historique) : jamais un texte du serveur ni du modèle.
  AUCUNE_SOURCE_FIABLE: "Je n'ai trouvé aucune source fiable pour répondre. Essayez de reformuler.",
  // Actions sur une Réponse (story 3.12, backend) : régénérer et évaluer. REGENERATION_IMPOSSIBLE sert aussi à « non évaluable ».
  MESSAGE_INTROUVABLE: "Ce message n'existe plus.",
  REGENERATION_IMPOSSIBLE: "Cette action n'est plus possible sur cette réponse.",
  // Confirmation d'envoi (story 5.4) : texte du dialogue ; le serveur ne renvoie que le code.
  PII_CONFIRMATION_REQUISE: "Votre message semble contenir des données personnelles. Voulez-vous vraiment l'envoyer ?",
  // Image d'une Source citée (story 3.10) et codes génériques du cadre applicatif : texte de repli, jamais un texte du serveur (story 8.2).
  IMAGE_INTROUVABLE: "Cette image n'est plus disponible.",
  NON_TROUVE: REPLI,
  METHODE_NON_AUTORISEE: REPLI,
  ERREUR_HTTP: REPLI,
  // Suppression de compte (story 8.1) : l'Administrateur ne supprime pas son compte par ce parcours.
  ADMIN_NON_SUPPRIMABLE: "Le compte administrateur ne peut pas être supprimé.",
} as const;

export type CodeErreurConnu = keyof typeof MESSAGES_ERREURS;

/** Texte de repli pour un code inconnu ou absent. */
export const MESSAGE_REPLI = REPLI;

export function estCodeConnu(code: string | undefined): code is CodeErreurConnu {
  return code !== undefined && Object.hasOwn(MESSAGES_ERREURS, code);
}

/** Retourne le texte français associé à un code d'erreur (repli si inconnu). */
export function messagePourCode(code: string | undefined): string {
  return estCodeConnu(code) ? MESSAGES_ERREURS[code] : MESSAGE_REPLI;
}
