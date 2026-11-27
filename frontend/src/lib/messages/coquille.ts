// Textes français de la coquille de l'application (navigation, profil, paramètres, mode d'affichage).
// Vouvoiement, sans point d'exclamation ni emoji.

import { DUREE_SAUVEGARDES_JOURS } from "./information";

export const TEXTES_COQUILLE = {
  marque: "Ragsco",
  navigation: "Navigation principale",
  nouvelleSession: "Nouvelle session",
  aucuneSession: "Vos sessions apparaîtront ici.",
  tableauDeBord: "Tableau de bord",
  documents: "Documents",
  etudiants: "Étudiants",
  statistiques: "Statistiques",
  ouvrirMenu: "Ouvrir le menu",
  fermerMenu: "Fermer le menu",
  menuTitre: "Menu",
  profil: "Profil",
  menuProfil: "Menu du profil",
  parametres: "Paramètres",
  deconnexion: "Se déconnecter",
  chargement: "Chargement du profil",
} as const;

export const TEXTES_PARAMETRES = {
  titre: "Paramètres",
  modeTitre: "Mode d'affichage",
  modeAide: "Choisissez l'apparence de l'interface. Votre choix vous suit d'un appareil à l'autre.",
  modes: {
    clair: "Clair",
    sombre: "Sombre",
    systeme: "Système",
  },
  modeActif: "Actif",
  echecEnregistrement: "La préférence n'a pas pu être enregistrée.",
  // Story 4.8 : suppression de tout l'historique (Étudiant seulement).
  historiqueTitre: "Historique",
  historiqueAide: "Vos sessions et leurs messages seront supprimés définitivement.",
  historiqueBouton: "Supprimer tout l'historique",
  historiqueDialogueTitre: "Supprimer tout l'historique ?",
  historiqueDialogueTexte: "Toutes vos sessions seront supprimées. Elles ne pourront pas être récupérées.",
  historiqueConfirmer: "Tout supprimer",
  historiqueSupprime: "Historique supprimé",
  historiqueEchec: "L'historique n'a pas pu être supprimé. Réessayez.",
  // Story 8.1 : suppression du compte (Étudiant seulement). La durée vient de `DUREE_SAUVEGARDES_JOURS` (story 8.9 / 8.14).
  compteTitre: "Compte",
  compteAide: "Votre compte, vos sessions et vos évaluations seront supprimés définitivement.",
  compteBouton: "Supprimer mon compte",
  compteDialogueTitre: "Supprimer mon compte ?",
  compteDialogueTexte: `Votre compte, vos sessions et vos évaluations seront supprimés définitivement. Cette action est irréversible. Les sauvegardes sont renouvelées sous ${DUREE_SAUVEGARDES_JOURS} jours.`,
  compteSaisie: "Pour confirmer, saisissez le mot SUPPRIMER.",
  compteMot: "SUPPRIMER",
  compteConfirmer: "Supprimer mon compte",
  compteEchec: "Le compte n'a pas pu être supprimé. Réessayez.",
} as const;
