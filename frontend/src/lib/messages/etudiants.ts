import { messagePourCode } from "./erreurs";

// Textes français de la page Étudiants de l'administration (stories 6.2 et 6.3) : liste, recherche, accès des comptes.
// Les messages d'erreur sont indexés par code : jamais le `message` du serveur. Vouvoiement, sans « ! » ni emoji.

export const TEXTES_ETUDIANTS = {
  titre: "Étudiants",
  introduction:
    "Cette page montre l'accès et le volume d'activité. Le contenu des sessions n'est jamais visible par l'administration.",
  recherche: "Rechercher une adresse",
  effacerRecherche: "Effacer la recherche",
  liste: "Liste des étudiants",
  chargement: "Chargement des étudiants",
  aucunEtudiant: "Aucun étudiant inscrit pour le moment.",
  aucunResultat: "Aucun étudiant ne correspond.",
  reessayer: "Réessayer",
  afficherPlus: "Afficher plus",
  colonnes: {
    adresse: "Adresse",
    statut: "Statut",
    derniere_connexion: "Dernière connexion",
    questions: "Questions",
    acces: "Accès",
  },
  trierPar: (colonne: string) => `Trier par ${colonne}`,
  statuts: {
    actif: "Actif",
    desactive: "Désactivé",
    administrateur: "Administrateur",
  },
  jamaisConnecte: "Jamais connecté",
  aujourdhui: (heure: string) => `Aujourd'hui, ${heure}`,
  hier: (heure: string) => `Hier, ${heure}`,
  nbQuestions: (n: number) => `${n} ${n > 1 ? "questions" : "question"}`,
  // Accès d'un compte (story 6.3).
  accesNom: (adresse: string) => `Accès du compte ${adresse}`,
  adminNonDesactivable: "Ne peut pas être désactivé",
  adminInfobulle: "Le compte administrateur ne peut pas être désactivé.",
  desactiverTitre: "Désactiver ce compte ?",
  desactiverTexte: "La personne ne pourra plus utiliser Ragsco tant que vous ne l'aurez pas réactivé.",
  desactiverAction: "Désactiver",
  reactiverTitre: "Réactiver ce compte ?",
  reactiverTexte: "La personne pourra de nouveau se connecter.",
  reactiverAction: "Réactiver",
  compteDesactive: "Compte désactivé",
  compteReactive: "Compte réactivé",
} as const;

export const MESSAGES_ACCES_COMPTE = {
  ADMIN_NON_DESACTIVABLE: "Le compte administrateur ne peut pas être désactivé.",
  COMPTE_INTROUVABLE: "Ce compte n'existe plus.",
} as const;

export function messagePourAcces(code: string | undefined): string {
  return code !== undefined && Object.hasOwn(MESSAGES_ACCES_COMPTE, code)
    ? MESSAGES_ACCES_COMPTE[code as keyof typeof MESSAGES_ACCES_COMPTE]
    : messagePourCode(code);
}
