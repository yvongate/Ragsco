// Textes de l'Accueil (salutation, titre, suggestions) et du compositeur de question.
// Vouvoiement, sans point d'exclamation ni emoji.

export const TEXTES_ACCUEIL = {
  salutation: "Bonjour",
  titre: "Que souhaitez-vous apprendre aujourd'hui ?",
  sousTitre:
    "Ragsco répond à partir des cours, TD, TP et anciens sujets disponibles. Chaque réponse cite ses sources ; une recherche web complète si les documents ne suffisent pas.",
  suggestionsLibelle: "Suggestions de questions",
  suggestions: [
    "Explique-moi les bases du Machine Learning.",
    "Quelle différence entre TCP et UDP ?",
    "Quelle est la différence entre une API REST et GraphQL ?",
    "Qu'est-ce que TCP et comment fiabilise-t-il la transmission ?",
  ],
} as const;

/** « Bonjour <prénom> », ou « Bonjour » seul si le prénom est inconnu. */
export function salutation(prenom: string | null | undefined): string {
  const p = prenom?.trim();
  return p ? `${TEXTES_ACCUEIL.salutation} ${p}` : TEXTES_ACCUEIL.salutation;
}

// Limite de la question (validation d'entrée, FR-4) et seuil d'apparition du compteur (80 %).
export const LONGUEUR_MAX_QUESTION = 2000;
export const SEUIL_COMPTEUR_QUESTION = 1600;

export const TEXTES_COMPOSITEUR = {
  libelle: "Votre question",
  placeholder: "Posez une question sur vos cours…",
  note: "Ragsco s'appuie d'abord sur les documents du cours. Réponse générée par IA : vérifiez les sources citées.",
  envoyer: "Envoyer la question",
  compteurLibelle: "Longueur de la question",
  trop: "Votre question dépasse 2 000 caractères. Raccourcissez-la pour l'envoyer.",
  // Annoncée une seule fois (région d'état) quand la saisie franchit 1 600 caractères.
  approche: "Vous approchez de la limite de 2 000 caractères.",
} as const;

/** Nombre avec espace fine insécable comme séparateur de milliers : « 1 612 ». */
export function formaterNombre(n: number): string {
  return String(Math.trunc(n)).replace(/\B(?=(\d{3})+(?!\d))/g, " ");
}

/** « 1 612 / 2 000 » */
export function texteCompteur(n: number): string {
  return `${formaterNombre(n)} / ${formaterNombre(LONGUEUR_MAX_QUESTION)}`;
}

// Textes de la zone de conversation (remplaçable, stories 3.4 et 3.5).
export const TEXTES_CONVERSATION = {
  zone: "Conversation",
  vousAvezDemande: "Votre question",
  reponseDeRagsco: "Réponse de Ragsco",
} as const;
