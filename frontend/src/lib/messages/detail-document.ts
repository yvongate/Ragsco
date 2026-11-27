import { messagePourCode } from "./erreurs";

// Textes français du détail d'un Document (story 2.7) : informations, modification, réindexation,
// renommage de Matière et passages en quarantaine. Les messages d'erreur sont indexés par code :
// jamais le `message` du serveur. Vouvoiement, sans « ! » ni emoji.

export const TEXTES_DETAIL = {
  titre: "Détail du document",
  retourListe: "Retour à la liste des documents",
  chargement: "Chargement du document",
  introuvable: "Ce document n'existe pas ou n'existe plus.",
  informations: "Informations",
  champs: {
    format: "Format",
    taille: "Taille",
    pages: "Pages",
    matiere: "Matière",
    categorie: "Catégorie",
    description: "Description",
    importeLe: "Date d'import",
    statut: "Statut",
    erreur: "Cause de l'échec",
    derniereIndexation: "Dernière indexation",
  },
  pagesInconnues: "Pas encore lu",
  aucuneDescription: "Aucune description.",
  aucuneIndexation: "Aucune indexation terminée",
  // Actions
  modifier: "Modifier",
  reindexer: "Réindexer",
  reindexerDejaEnCours: "L'indexation est déjà en cours pour ce document.",
  // Formulaire de modification
  modificationTitre: "Modifier le document",
  enregistrer: "Enregistrer",
  annuler: "Annuler",
  modificationsEnregistrees: "Modifications enregistrées",
  aucuneModification: "Aucune modification à enregistrer.",
  // Renommage de Matière
  renommerMatiere: "Renommer cette matière",
  nouveauNomMatiere: "Nouveau nom de la matière",
  renommerAction: "Renommer",
  annulerRenommage: "Annuler le renommage",
  matiereRenommee: "Matière renommée",
  dialogueRenommerTitre: "Renommer la matière ?",
  dialogueRenommerTexte: (n: number) =>
    n === 1
      ? "Le nouveau nom s'appliquera au document de cette matière."
      : `Le nouveau nom s'appliquera aux ${n} documents de cette matière.`,
  // Réindexation
  dialogueReindexerTitre: "Réindexer le document ?",
  dialogueRelancerTitre: "Relancer l'indexation ?",
  dialogueReindexerTexte:
    "Le document ne pourra plus être interrogé pendant la réindexation. Les décisions prises sur les passages en quarantaine seront perdues.",
  reindexationLancee: "Réindexation lancée",
  // Quarantaine
  quarantaineTitre: "Passages en quarantaine",
  quarantaineExplication:
    "Ces passages ressemblent à des instructions cachées. Ils ne sont pas utilisés pour répondre tant que vous ne les avez pas autorisés.",
  quarantaineChargement: "Chargement des passages en quarantaine",
  quarantaineVide: "Aucun passage en quarantaine pour le moment.",
  page: (n: number) => `Page ${n}`,
  nature: { texte: "Texte du document", visuel: "Description générée" },
  tronque: "Texte tronqué.",
  autoriser: "Autoriser ce passage",
  retirer: "Retirer ce passage",
  // Noms accessibles : nature, page et section distinguent deux passages d'une même page.
  autoriserPassage: (nature: string, page: number, section: string | null) =>
    `Autoriser ce passage : ${nature}, page ${page}${section ? `, ${section}` : ""}`,
  retirerPassage: (nature: string, page: number, section: string | null) =>
    `Retirer ce passage : ${nature}, page ${page}${section ? `, ${section}` : ""}`,
  dialogueAutoriserTitre: "Autoriser ce passage ?",
  dialogueAutoriserTexte: "Ce passage sera utilisé pour répondre aux questions.",
  dialogueAutoriserAction: "Autoriser",
  dialogueRetirerTitre: "Retirer ce passage ?",
  dialogueRetirerTexte: "Ce passage sera supprimé du document et ne pourra pas être récupéré.",
  dialogueRetirerAction: "Retirer",
  passageAutorise: "Passage autorisé",
  passageRetire: "Passage retiré",
  // Divers
  actualisationEchouee: "L'actualisation a échoué. Nouvelle tentative en cours.",
  fermer: "Fermer",
} as const;

// Erreurs propres au détail (modification, renommage, passages) ; les autres codes (422, 503, réseau)
// utilisent la table des erreurs.
export const MESSAGES_DETAIL = {
  DOCUMENT_INTROUVABLE: "Ce document n'existe plus.",
  INDEXATION_NON_RELANCABLE: "Cette indexation n'est pas relançable dans son état actuel.",
  MATIERE_EXISTANTE: "Cette matière existe déjà.",
  MATIERE_INTROUVABLE: "Cette matière n'existe plus.",
  PASSAGE_OBSOLETE: "Ce passage n'est plus à traiter. La liste a été actualisée.",
  PASSAGE_INTROUVABLE: "Ce passage n'existe plus. La liste a été actualisée.",
} as const;

export function messagePourDetail(code: string | undefined): string {
  return code !== undefined && Object.hasOwn(MESSAGES_DETAIL, code)
    ? MESSAGES_DETAIL[code as keyof typeof MESSAGES_DETAIL]
    : messagePourCode(code);
}
