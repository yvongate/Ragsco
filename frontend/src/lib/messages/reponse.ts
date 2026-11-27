// Textes du rendu de la Réponse (story 3.5b) : annonce de fin de génération, bouton « Aller en bas »,
// blocs de code, tableaux. Vouvoiement, sans « ! » ni emoji.

export const TEXTES_REPONSE = {
  // Annoncée une seule fois aux lecteurs d'écran à la fin de génération, jamais fragment par fragment
  // (texte à valider).
  reponsePrete: "La réponse est prête.",
  allerEnBas: "Aller en bas",
  // Bloc de code : bouton, toast de succès (role="status") et repli si le presse-papiers est refusé.
  copier: "Copier",
  copierLeCode: "Copier le code",
  codeCopie: "Code copié",
  copieImpossible: "La copie a échoué. Sélectionnez le code puis copiez-le.",
  blocDeCode: "Bloc de code",
  tableau: "Tableau",
  notes: "Notes",
  retourAuTexte: "Retour au texte",
  // Réponse de décision `web` (story 3.11) : phrase fixe affichée avant le texte, jamais écrite par le modèle.
  ouvertureWeb: "Vos cours ne couvrent pas cette question. Voici ce que dit le web.",
  // Note sous la Réponse quand le complément web n'a pas pu être consulté (décision `mixte`).
  webNonConsulte: "Le complément web n'a pas pu être consulté ; cette réponse s'appuie sur vos cours seuls.",
  // Repli sans mise en forme (réponse trop longue ou trop imbriquée, ou échec du rendu).
  sansMiseEnForme: "Cette réponse est affichée sans mise en forme.",
} as const;
