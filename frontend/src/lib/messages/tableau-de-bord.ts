// Textes français du tableau de bord et de la page Statistiques de l'administration (stories 6.4 et 6.6).
// Aucun contenu de Session : seulement des chiffres agrégés. Vouvoiement, sans « ! » ni emoji.

const pluriel = (n: number, un: string, plusieurs: string) => `${n} ${n > 1 ? plusieurs : un}`;

export const TEXTES_TABLEAU_DE_BORD = {
  titre: "Tableau de bord",
  chargement: "Chargement du tableau de bord",
  erreur: "Le tableau de bord n'a pas pu être chargé.",
  reessayer: "Réessayer",
  aucuneActivite: "Aucune activité pour le moment.",
  aucunDocument: "Aucun document pour le moment. Importez le premier pour que les Étudiants puissent l'interroger.",
  importer: "Importer des documents",
  voirDocuments: "Voir les Documents",
  tuiles: {
    documents: "Documents",
    etudiants: "Étudiants",
    sessions: "Sessions créées",
    questions: "Questions",
  },
  indexes: (n: number) => pluriel(n, "indexé", "indexés"),
  enCours: (n: number) => `${n} en cours`,
  enEchec: (n: number) => `${n} en échec`,
  enAttente: (n: number) => `${n} en attente`,
  dontDesactives: (n: number) => `dont ${pluriel(n, "désactivé", "désactivés")}`,
  surSeptJours: (n: number) => `${n} sur 7 jours`,
  surTrenteJours: (n: number) => `${n} sur 30 jours`,
  // Noms annoncés par les lecteurs d'écran (un groupe nommé par tuile).
  nomDocuments: (d: { total: number; indexes: number; en_cours: number; en_attente: number; en_echec: number }) =>
    `Documents : ${d.total} au total, ${d.indexes} ${d.indexes > 1 ? "indexés" : "indexé"}, ${d.en_cours} en cours, ${d.en_echec} en échec` +
    (d.en_attente > 0 ? `, ${d.en_attente} en attente` : ""),
  nomEtudiants: (inscrits: number, desactives: number) =>
    `Étudiants : ${inscrits} inscrits` + (desactives > 0 ? `, dont ${desactives} ${desactives > 1 ? "désactivés" : "désactivé"}` : ""),
  nomSessions: (n: number) => `Sessions créées : ${n}`,
  nomQuestions: (total: number, sept: number, trente: number) =>
    `Questions : ${total} au total, ${sept} sur 7 jours, ${trente} sur 30 jours`,
  // Graphique « Questions par jour ».
  graphiqueTitre: "Questions par jour",
  graphiqueNote: "Nombre de questions posées par l'ensemble des étudiants. Aucun contenu de session n'est affiché.",
  joursUtc: "jours UTC",
  // Activité récente.
  activiteTitre: "Activité récente des documents",
  activiteListe: "Derniers documents modifiés",
} as const;

export const TEXTES_PERIODE = {
  groupe: "Période",
  sept: "7 jours",
  trente: "30 jours",
  septDerniers: "7 derniers jours",
  trenteDerniers: "30 derniers jours",
  annonce: (jours: number) => `Période : ${jours} jours`,
} as const;

export const TEXTES_GRAPHIQUES = {
  afficherTableau: "Afficher en tableau",
  afficherGraphique: "Afficher le graphique",
  tableauAffiche: "Tableau affiché",
  graphiqueAffiche: "Graphique affiché",
  colonneJour: "Jour",
  tableauDe: (titre: string) => `${titre}, en tableau`,
  // Résumés chiffrés des graphiques (nom accessible du `role="img"`).
  resumeCourbe: (titre: string, jours: number, total: number, maximum: number, jourMax: string) =>
    `${titre} sur ${jours} jours : total ${total}, maximum ${maximum} le ${jourMax}.`,
  resumeCourbeVide: (titre: string, jours: number) => `${titre} sur ${jours} jours : aucune donnée.`,
  resumeClassement: (titre: string, jours: number, lignes: string) => `${titre} sur ${jours} jours : ${lignes}.`,
} as const;

export const TEXTES_STATISTIQUES = {
  titre: "Statistiques",
  chargement: "Chargement des statistiques",
  erreur: "Les statistiques n'ont pas pu être chargées.",
  reessayer: "Réessayer",
  entete: "Données agrégées et anonymes : aucune question individuelle n'est lisible.",
  insuffisant: "Pas assez de données pour afficher ce graphique.",
  vide: "Aucune donnée sur cette période.",
  matieres: {
    titre: "Matières les plus interrogées",
    explication: "Nombre de questions posées par Matière.",
    colonne: "Matière",
    valeur: "Questions",
  },
  documents: {
    titre: "Documents les plus cités",
    explication: "Nombre de fois où un Document a servi de source à une réponse.",
    colonne: "Document",
    valeur: "Citations",
    jamaisCites: "Jamais cité sur la période :",
    verifier: "Pensez à vérifier qu'il est bien indexé.",
  },
  questions: {
    titre: "Évolution des questions",
    explication: "Nombre de questions posées chaque jour par l'ensemble des étudiants.",
    valeur: "Questions",
    total: (n: number) => `${n} ${n > 1 ? "questions" : "question"} sur la période`,
  },
  erreurs: {
    titre: "Erreurs de l'assistant",
    explication: "Pannes du service de réponse ou de recherche, hors refus et retraits",
    valeur: "Erreurs",
    total: (n: number) => `${n} ${n > 1 ? "erreurs" : "erreur"} sur la période`,
  },
} as const;

// Bloc « Déclenchements de garde-fous » de la page Statistiques (story 6.7) : totaux agrégés, jamais un texte de question.
export const TEXTES_DECLENCHEMENTS = {
  titre: "Déclenchements de garde-fous",
  explication: "Totaux agrégés, sans contenu de question.",
  chargement: "Chargement des déclenchements de garde-fous",
  erreur: "Les déclenchements de garde-fous n'ont pas pu être chargés.",
  reessayer: "Réessayer",
  aucun: "Aucun déclenchement sur la période.",
  tuiles: {
    demandes_refusees: "Demandes refusées",
    tentatives_injection: "Tentatives d'injection",
    reponses_retirees: "Réponses retirées",
    depassements_limite_minute: "Dépassements de la limite par minute",
  },
  colonne: "Déclenchement",
  valeur: "Total",
  motifs: {
    sources_insuffisantes: "Réponses retirées : sources insuffisantes",
    verification_indisponible: "Réponses retirées : vérification indisponible",
    contenu_non_conforme: "Réponses retirées : contenu non conforme",
    reponse_trop_longue: "Réponses retirées : réponse trop longue",
  },
  autres: {
    pii_detectee: "Données personnelles détectées",
    source_ecartee: "Sources écartées",
    limite_ip: "Dépassements de la limite par adresse IP",
  },
  hausse: (rapport: number | null) =>
    rapport === null
      ? "Hausse inhabituelle par rapport aux 30 derniers jours."
      : `Hausse inhabituelle : ${rapport} fois la moyenne des 30 derniers jours.`,
  nomTuile: (libelle: string, total: number) => `${libelle} : ${total}`,
} as const;
