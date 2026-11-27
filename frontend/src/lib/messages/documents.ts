import { messagePourCode } from "./erreurs";

// Textes français de l'écran Documents (import, liste, statuts, états). Les messages d'erreur
// d'import sont indexés par code : jamais le `message` du serveur. Vouvoiement, sans « ! » ni emoji.

export const TEXTES_DOCUMENTS = {
  titre: "Documents",
  importer: "Importer des documents",
  fermerFormulaire: "Fermer le formulaire",
  formulaireTitre: "Importer des documents",
  fichier: "Fichier",
  nom: "Nom",
  nomRequis: "Saisissez un nom.",
  matiere: "Matière",
  matiereRequise: "Choisissez une matière.",
  matiereVide: "Choisir une matière",
  creerMatiere: "Créer une matière",
  nouvelleMatiere: "Nom de la nouvelle matière",
  nouvelleMatiereRequise: "Saisissez le nom de la matière.",
  matieresIndisponibles: "La liste des matières n'a pas pu être chargée.",
  categorie: "Catégorie",
  categorieRequise: "Choisissez une catégorie.",
  categorieVide: "Choisir une catégorie",
  description: "Description (facultative)",
  compteur: (n: number, max: number) => `${n} / ${max} caractères`,
  annuler: "Annuler",
  reessayer: "Réessayer",
  voirExistant: "Voir le document existant",
  // Liste
  liste: "Liste des documents",
  recherche: "Rechercher un document",
  effacerRecherche: "Effacer la recherche",
  afficherPlus: "Afficher plus",
  chargement: "Chargement des documents",
  aucunDocument: "Aucun document pour le moment. Importez le premier pour que les Étudiants puissent l'interroger.",
  aucunResultat: "Aucun document ne correspond.",
  filtreExistant: "Seul le document existant est affiché.",
  afficherTous: "Afficher tous les documents",
  colonnes: {
    nom: "Nom",
    matiere: "Matière",
    categorie: "Catégorie",
    format: "Format",
    taille: "Taille",
    importe_le: "Date d'import",
    statut: "Statut",
    actions: "Actions",
  },
  trierPar: (colonne: string) => `Trier par ${colonne}`,
  categories: {
    cours: "Cours",
    td: "TD",
    tp: "TP",
    examen: "Examen",
    ancien_sujet: "Ancien sujet",
    support_complementaire: "Support complémentaire",
  },
  // Suivi de l'indexation (story 2.4)
  progressionLibelle: (nom: string, traitees: number, total: number) =>
    `Indexation de ${nom} : page ${traitees} sur ${total}`,
  progressionIndeterminee: (nom: string) => `Indexation de ${nom} en cours`,
  progressionPages: (traitees: number, total: number) => `${traitees} / ${total} pages`,
  indexe: (nom: string) => `Document indexé : ${nom}`,
  annonceIndexe: (nom: string) => `Indexation terminée : ${nom}`,
  voirEchec: "Voir le détail de l'échec",
  masquerEchec: "Masquer le détail de l'échec",
  relancer: "Relancer l'indexation",
  actualisationEchouee: "L'actualisation a échoué. Nouvelle tentative en cours.",
  contenuSuspect: "Contenu suspect détecté",
  voirDetail: "Voir le détail",
  statuts: {
    en_attente: "En attente",
    en_cours: "En cours",
    termine: "Terminé",
    echec: "Échec",
  },
} as const;

export type CategorieDocument = keyof typeof TEXTES_DOCUMENTS.categories;
export type StatutDocument = keyof typeof TEXTES_DOCUMENTS.statuts;

export const MESSAGES_IMPORT = {
  FICHIER_TROP_VOLUMINEUX: "Fichier trop volumineux (25 Mo maximum).",
  FORMAT_NON_PRIS_EN_CHARGE: "Format non pris en charge.",
  FICHIER_REFUSE: "Ce fichier n'a pas pu être accepté.",
  DOUBLON: "Ce document a déjà été importé.",
  DOCUMENT_EN_SUPPRESSION: "Ce document est en cours de suppression. Réessayez dans un instant.",
} as const;

export type CodeImport = keyof typeof MESSAGES_IMPORT;

// Fichiers Word et PowerPoint (story 2.6) : même message pour les deux, choisi à partir du code ET de
// `details.format_detecte` (jamais écrit par le backend).
export const MESSAGE_CONVERTIR_EN_PDF = "Convertissez ce fichier en PDF avant l'import.";
export const FORMATS_BUREAUTIQUES_DETECTES = ["docx", "pptx"] as const;
export type FormatBureautique = (typeof FORMATS_BUREAUTIQUES_DETECTES)[number];

// Extensions refusées dès la sélection, sans appel serveur (le contrôle du serveur reste la référence).
const FORMAT_PAR_EXTENSION: Record<string, FormatBureautique> = {
  docx: "docx",
  doc: "docx",
  pptx: "pptx",
  ppt: "pptx",
};

export function estFormatBureautique(format: string | null | undefined): format is FormatBureautique {
  return typeof format === "string" && (FORMATS_BUREAUTIQUES_DETECTES as readonly string[]).includes(format);
}

/** Format Word ou PowerPoint annoncé par l'extension du nom (`.docx`, `.doc`, `.pptx`, `.ppt`), sinon `undefined`. */
export function formatBureautiqueParExtension(nomFichier: string): FormatBureautique | undefined {
  const point = nomFichier.lastIndexOf(".");
  if (point < 0) return undefined;
  const extension = nomFichier.slice(point + 1).trim().toLowerCase();
  return Object.hasOwn(FORMAT_PAR_EXTENSION, extension) ? FORMAT_PAR_EXTENSION[extension] : undefined;
}

/** Message d'un refus d'import : le détail `format_detecte` ne compte que pour `FORMAT_NON_PRIS_EN_CHARGE`. */
export function messagePourImport(code: string, formatDetecte?: string | null): string | undefined {
  if (code === "FORMAT_NON_PRIS_EN_CHARGE" && estFormatBureautique(formatDetecte)) return MESSAGE_CONVERTIR_EN_PDF;
  return estCodeImport(code) ? MESSAGES_IMPORT[code] : undefined;
}

export function estCodeImport(code: string | undefined): code is CodeImport {
  return code !== undefined && Object.hasOwn(MESSAGES_IMPORT, code);
}

const MESSAGE_ECHEC_GENERIQUE = "L'indexation a échoué. Relancez-la.";

// Message de l'échec d'indexation par `code_erreur` : jamais le message technique du serveur.
export const MESSAGES_ECHEC = {
  AUCUN_TEXTE: "Aucun texte ni aucune description exploitable n'a pu être extrait de ce document.",
  FICHIER_ILLISIBLE: "Ce document n'a pas pu être lu. Il est peut-être corrompu ou protégé par un mot de passe.",
  NOMBRE_PAGES_EXCEDE: "Ce document dépasse le nombre de pages autorisé.",
  INDEXATION_DELAI_DEPASSE: "L'indexation a pris trop de temps et a été arrêtée.",
  FOURNISSEUR_IA_INDISPONIBLE: "Le service d'analyse est indisponible. Relancez l'indexation dans un instant.",
  VISION_INDISPONIBLE:
    "La lecture des pages par l'analyse d'image est indisponible. Relancez l'indexation dans un instant.",
  STOCKAGE_INDISPONIBLE: "Le stockage des fichiers est indisponible. Relancez l'indexation dans un instant.",
  IA_CREDIT_EPUISE:
    "Le crédit du fournisseur d'IA est épuisé. Rechargez le crédit, puis relancez l'indexation.",
  ERREUR_INTERNE: MESSAGE_ECHEC_GENERIQUE,
} as const;

/** Tout code inconnu ou nul donne le message générique. */
export function messagePourEchec(code: string | null | undefined): string {
  return typeof code === "string" && Object.hasOwn(MESSAGES_ECHEC, code)
    ? MESSAGES_ECHEC[code as keyof typeof MESSAGES_ECHEC]
    : MESSAGE_ECHEC_GENERIQUE;
}

// Erreurs propres à la relance ; les autres codes (503, réseau) utilisent la table des erreurs.
export const MESSAGES_RELANCE = {
  INDEXATION_NON_RELANCABLE: "Cette indexation n'est pas relançable dans son état actuel.",
  DOCUMENT_INTROUVABLE: "Ce document n'existe plus.",
} as const;

export function messagePourRelance(code: string | undefined): string {
  return code !== undefined && Object.hasOwn(MESSAGES_RELANCE, code)
    ? MESSAGES_RELANCE[code as keyof typeof MESSAGES_RELANCE]
    : messagePourCode(code);
}
