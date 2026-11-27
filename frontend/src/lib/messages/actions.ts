// Textes des actions sous une Réponse (story 3.12) : copier, régénérer, évaluer. Vouvoiement, sans « ! » ni emoji.
// Les noms sont aussi les noms accessibles des boutons ; l'infobulle reprend le même texte.

export const TEXTES_ACTIONS = {
  groupe: "Actions sur la réponse",
  copier: "Copier la réponse",
  regenerer: "Régénérer la réponse",
  utile: "Réponse utile",
  peuUtile: "Réponse peu utile",
  // Toast de succès (role="status") ; l'icône du bouton devient une coche pendant 1,5 s.
  copie: "Copié",
  copieImpossible: "Copie impossible. Sélectionnez le texte à la main.",
  // Réponse interrompue sans texte conservé : mention fixe (« Régénérer » reste proposé).
  reponseInterrompue: "Cette réponse a été interrompue.",
  // Échec d'enregistrement d'une évaluation (code inconnu ou panne réseau) : l'état affiché revient en arrière.
  evaluationEchec: "Votre avis n'a pas pu être enregistré. Réessayez dans un instant.",
} as const;
