// Textes du refus de garde-fou et de la limite de débit (story 5.3). Le serveur ne renvoie que des codes
// (`REFUS_GARDE_FOU`, `RATE_LIMITED`, AR-26) ; les phrases des bandeaux sont `MESSAGES_ERREURS` (erreurs.ts), lues par
// `messagePourCode`. Jamais le nom d'une règle ni d'une catégorie, jamais « Quota », « Limite atteinte » ni une heure.
// Vouvoiement, sans « ! » ni emoji.

export const TEXTES_GARDE_FOUS = {
  // Bouton du bandeau de refus : replace la question dans le compositeur.
  reformuler: "Reformuler",
  // Annoncé UNE fois, quand le décompte de la limite par minute se termine.
  reactivation: "Vous pouvez de nouveau envoyer une question.",
  // Toast d'une limite reçue sur une route autre que l'envoi (liste, historique, Paramètres).
  tropDeDemandes: "Trop de demandes en peu de temps. Patientez quelques instants.",
} as const;

// Dialogue de confirmation d'envoi d'une question contenant des données personnelles (story 5.4). La phrase du dialogue est
// `MESSAGES_ERREURS.PII_CONFIRMATION_REQUISE` (lue par `messagePourCode`). « Modifier » est le focus par défaut.
export const TEXTES_PII = {
  titre: "Données personnelles",
  modifier: "Modifier",
  envoyerQuandMeme: "Envoyer quand même",
} as const;

// Réponse retirée (story 5.8). Le serveur ne renvoie que le `motif` (code) ; les phrases sont lues ici, jamais produites par le
// serveur ni le modèle. Aucune règle ni nom de contrôle n'est nommé. Un motif absent ou inconnu retombe sur la phrase neutre
// de `contenu_non_conforme` (« Reformuler »).
export const TEXTES_RETRAIT = {
  // Début de l'annonce vocale, suivi du texte du bandeau.
  annonce: "Réponse retirée.",
  motifs: {
    sources_insuffisantes: "Réponse retirée : sources insuffisantes. Reformulez votre question.",
    verification_indisponible: "Réponse retirée : la vérification n'a pas pu être effectuée. Renvoyez votre question dans un instant.",
    contenu_non_conforme: "Réponse retirée : elle ne respecte pas les règles de l'assistant.",
    reponse_trop_longue: "Réponse retirée : elle était trop longue. Reformulez votre question.",
  },
} as const;

export type ActionRetrait = "reformuler" | "renvoyer";

/** Texte du bandeau et action proposée pour un motif de retrait ; « Renvoyer » seulement après `verification_indisponible`. */
export function retraitPourMotif(motif: string | null | undefined): { texte: string; action: ActionRetrait } {
  const connu = typeof motif === "string" && Object.hasOwn(TEXTES_RETRAIT.motifs, motif);
  const cle = (connu ? motif : "contenu_non_conforme") as keyof typeof TEXTES_RETRAIT.motifs;
  return { texte: TEXTES_RETRAIT.motifs[cle], action: cle === "verification_indisponible" ? "renvoyer" : "reformuler" };
}

/** Texte annoncé une fois quand une Réponse est retirée. */
export function annonceRetrait(motif: string | null | undefined): string {
  return `${TEXTES_RETRAIT.annonce} ${retraitPourMotif(motif).texte}`;
}

/** Décompte affiché dans le bandeau de la limite par minute : « N s » (masqué aux lecteurs d'écran). */
export function texteDecompte(secondes: number): string {
  return `${Math.max(0, Math.trunc(secondes))} s`;
}
