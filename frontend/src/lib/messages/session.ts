// Textes de la page d'une Session (story 3.4). Les erreurs de chargement passent par `messagePourCode`
// (jamais le `message` du serveur). Vouvoiement, sans « ! » ni emoji.

export const TEXTES_SESSION = {
  titre: "Conversation",
  chargement: "Chargement de la conversation",
  introuvable: "Cette session n'existe plus.",
  retourAccueil: "Retour à l'Accueil",
  reessayer: "Réessayer",
  messagesPrecedents: "Afficher les messages précédents",
  messagesPrecedentsEchec: "Les messages précédents n'ont pas pu être chargés.",
  reponseNonDisponible: "La réponse n'est pas encore disponible.",
  actualiser: "Actualiser",
  actualisationEchec: "La conversation n'a pas pu être actualisée.",
} as const;
