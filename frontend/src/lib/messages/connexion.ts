// Textes français de la connexion, de l'accès refusé et de la connexion expirée.
// Vouvoiement, sans point d'exclamation ni emoji. Le mot « session » n'est pas employé ici.

export const TEXTES_CONNEXION = {
  marque: "Ragsco",
  phrase: "Connectez-vous avec votre compte GitHub.",
  bouton: "Continuer avec GitHub",
  occupe: "Connexion en cours…",
  echec: "La connexion a échoué. Réessayez.",
  // À valider : texte propre à la connexion, sans mention d'adresse non autorisée.
  limite: "Trop de connexions ont été tentées depuis votre réseau. Patientez quelques minutes, puis réessayez.",
  traitement: "Connexion en cours…",
  chargement: "Chargement…",
  // Story 8.1 : affiché (role="status") sur la carte de connexion après la suppression du compte.
  compteSupprime: "Votre compte a été supprimé.",
} as const;

export const TEXTES_EXPIRATION = {
  message: "Votre connexion a expiré. Reconnectez-vous.",
  bouton: "Se reconnecter",
} as const;

export const TEXTES_ACCES_REFUSE = {
  titre: "Accès refusé",
  administration: "Cette page est réservée à l'administration.",
  retourAccueil: "Retour à l'accueil",
  desactive: "Votre compte a été désactivé. Contactez votre administration.",
  changerDeCompte: "Changer de compte",
} as const;

export const TEXTES_ESPACES = {
  accueilTitre: "Accueil",
  adminTitre: "Administration",
  deconnexion: "Se déconnecter",
} as const;
