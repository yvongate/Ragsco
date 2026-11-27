// Textes des étapes de recherche affichées avant le premier jeton (story 3.7). Aucun jargon technique
// (pas de « embeddings », « Tavily », « notation », « RRF »). Vouvoiement, sans « ! » ni emoji.

const pluriel = (n: number, singulier: string, plur: string) => `${n} ${n === 1 ? singulier : plur}`;

export const TEXTES_ETAPES = {
  // Ligne dépliable qui remplace les étapes dès le premier jeton.
  voirLesEtapes: "Voir les étapes de la recherche",
  liste: "Étapes de la recherche",
  analyse: "Analyse de votre question",
  // Étape `verification` (story 5.6) : contrôle de la Réponse avant sa fin ; aucun détail du contrôle.
  verification: "Vérification de la réponse",
  // Étape `reprise` : la réponse affichée est effacée puis réécrite une fois.
  reprise: "Je vérifie et je reformule",
  // Étape `recherche` de source web (story 3.11) ; jamais le nom du service de recherche.
  rechercheWeb: "Les cours ne suffisent pas : recherche web complémentaire",
  recherche: (nbDocuments: number | null): string =>
    nbDocuments === null
      ? "Recherche dans vos documents"
      : nbDocuments === 0
        ? "Aucun document à interroger"
        : `Recherche dans ${pluriel(nbDocuments, "document", "documents")}`,
  passages: (nbPassages: number, nbDocuments: number | null): string =>
    nbPassages === 0
      ? "Aucun passage pertinent dans vos cours"
      : nbDocuments === null || nbDocuments === 0
        ? `${pluriel(nbPassages, "passage pertinent", "passages pertinents")}`
        : `${pluriel(nbPassages, "passage pertinent", "passages pertinents")} dans ${pluriel(nbDocuments, "document", "documents")}`,
} as const;
