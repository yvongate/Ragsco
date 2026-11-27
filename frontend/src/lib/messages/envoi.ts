// Textes de l'envoi d'une question et de la lecture de la Réponse en direct (story 3.5a).
// Les erreurs passent par `messagePourCode` (erreurs.ts). Vouvoiement, sans « ! » ni emoji.

export const TEXTES_ENVOI = {
  // Annoncé une seule fois aux lecteurs d'écran tant qu'aucun contenu n'est arrivé.
  rechercheEnCours: "Recherche en cours",
  // Note sous la Réponse quand `fin.sujet_sensible` est vrai.
  sujetSensible: "Ragsco est une IA et peut se tromper ; elle ne remplace pas un professionnel.",
  noteInformation: "Information",
  avertissement: "Avertissement",
} as const;
