// Textes de l'arrêt d'une génération, des pannes, du renvoi et de la perte de connexion (story 3.13b).
// Les messages par code de panne sont dans `erreurs.ts` (`messagePourCode`). Vouvoiement, sans « ! » ni emoji.

export const TEXTES_PANNES = {
  // Bouton Stop (remplace le bouton d'envoi pendant une génération) : nom accessible.
  arreter: "Arrêter la génération",
  // Mention sous le texte conservé après un arrêt volontaire.
  generationInterrompue: "Génération interrompue.",
  regenerer: "Régénérer",
  // Action principale après une panne : même question, même identifiant d'envoi.
  renvoyer: "Renvoyer",
  // Coupure du flux sans `fin` (texte partiel conservé).
  reponseInterrompue: "Réponse interrompue",
  reponseInterrompueDetail: "La réponse a été interrompue. Le texte reçu est conservé.",
  // Connexion expirée en cours de flux : le brouillon et la question sont conservés.
  reconnecter: "Se reconnecter",
  // Bandeau du navigateur hors ligne.
  horsLigne: "Vous êtes hors ligne.",
  // Sous « Renvoyer » désactivé hors ligne.
  renvoyerHorsLigne: "Vous pourrez renvoyer votre question au retour de la connexion.",
} as const;
