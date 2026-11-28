// Textes de l'Accueil (salutation, titre, sous-titre) et du compositeur de question.
// Vouvoiement, sans point d'exclamation ni emoji.

export const TEXTES_ACCUEIL = {
  salutation: "Bonjour",
  titre: "Que souhaitez-vous apprendre aujourd'hui ?",
  sousTitre: "Posez une question sur vos cours. Ragsco cite ses sources.",
} as const;

/** « Bonjour <prénom> », ou « Bonjour » seul si le prénom est inconnu. */
export function salutation(prenom: string | null | undefined): string {
  const p = prenom?.trim();
  return p ? `${TEXTES_ACCUEIL.salutation} ${p}` : TEXTES_ACCUEIL.salutation;
}

// Limite de la question (validation d'entrée, FR-4) et seuil d'apparition du compteur (80 %). La limite en vigueur vient du
// profil (`longueur_max_question`, story 9.4) ; `LONGUEUR_MAX_QUESTION` est celle d'une question, et la valeur par défaut.
export const LONGUEUR_MAX_QUESTION = 2000;

/** Longueur à partir de laquelle le compteur est visible pour une limite donnée. */
export function seuilCompteur(limite: number): number {
  return Math.floor((limite * 4) / 5);
}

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
export function texteCompteur(n: number, limite: number = LONGUEUR_MAX_QUESTION): string {
  return `${formaterNombre(n)} / ${formaterNombre(limite)}`;
}

/** Refus de longueur pour une limite donnée (2 000 : le texte du refus d'une question, aussi celui du serveur). */
export function texteTropLong(limite: number): string {
  return limite === LONGUEUR_MAX_QUESTION
    ? TEXTES_COMPOSITEUR.trop
    : `Votre message dépasse ${formaterNombre(limite)} caractères. Raccourcissez-le pour l'envoyer.`;
}

/** Annonce unique à l'approche de la limite. */
export function texteApproche(limite: number): string {
  return limite === LONGUEUR_MAX_QUESTION
    ? TEXTES_COMPOSITEUR.approche
    : `Vous approchez de la limite de ${formaterNombre(limite)} caractères.`;
}

// Textes de la zone de conversation (remplaçable, stories 3.4 et 3.5).
export const TEXTES_CONVERSATION = {
  zone: "Conversation",
  vousAvezDemande: "Votre question",
  reponseDeRagsco: "Réponse de Ragsco",
} as const;
