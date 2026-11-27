// Textes de l'information de première connexion et de « Vos données et leur conservation ».
// Vouvoiement, sans point d'exclamation ni emoji.

// Durée de conservation des sauvegardes après une suppression de compte (valeur égale à celle de la
// story 8.9). Utilisée par la phrase de « Vos données et leur conservation » et par le dialogue de suppression du compte (story 8.1).
export const DUREE_SAUVEGARDES_JOURS = 30;

// Phrase complémentaire de la story 8.1 (suppression du compte), affichée par `texteConservation`.
export const PHRASE_SUPPRESSION_COMPTE = `Vous pouvez supprimer votre compte depuis les Paramètres : vos sessions disparaissent aussitôt, puis des sauvegardes sous ${DUREE_SAUVEGARDES_JOURS} jours.`;

// Vrai depuis la story 8.1 : la suppression du compte existe (page Paramètres).
export const SUPPRESSION_COMPTE_DISPONIBLE = true;

const TEXTE_CONSERVATION =
  "Vos questions sont conservées jusqu'à ce que vous les supprimiez. L'administration n'y a pas accès. Pour fonctionner, Ragsco fait appel à des prestataires (réponses, recherche web, hébergement) ; les traces techniques sont masquées.";

export function texteConservation(suppressionCompte: boolean = SUPPRESSION_COMPTE_DISPONIBLE): string {
  return suppressionCompte ? `${TEXTE_CONSERVATION} ${PHRASE_SUPPRESSION_COMPTE}` : TEXTE_CONSERVATION;
}

export const TEXTES_INFORMATION = {
  encadre: "Information",
  texte: "Les réponses sont générées par une IA et peuvent contenir des erreurs.",
  compris: "J'ai compris",
  echecEnregistrement: "Votre confirmation n'a pas pu être enregistrée. Réessayez.",
  lienDonnees: "Vos données et leur conservation",
} as const;
