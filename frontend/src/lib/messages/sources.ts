// Textes des citations [n], des chips de sources et du panneau d'extrait (story 3.9). Vouvoiement, sans « ! »
// ni emoji. Les noms de documents, titres et extraits sont des DONNÉES : ils ne sont jamais écrits ici.
// Textes à valider : « Extrait indisponible. », « Page non disponible pour ce format. » et les libellés d'action.

export const TEXTES_SOURCES = {
  // Groupe de chips sous la Réponse (en-tête de liste lu par les lecteurs d'écran).
  groupeCours: "Sources de cours",
  // Groupe distinct de Sources web (story 3.11), toujours après les cours.
  groupeWeb: "Complément web — hors des cours",
  lienExterne: "lien externe",
  pageCourte: (page: number): string => `p. ${page}`,
  plusDeSources: (n: number): string => `+${n} ${n === 1 ? "source" : "sources"}`,
  moinsDeSources: "Afficher moins de sources",
  descriptionGeneree: "Description générée",
  // Nom d'une citation : « Source 1 : Réseaux_informatiques, page 12 » (sans « page » si elle est inconnue).
  nomSource: (ordre: number, titre: string, page: number | null): string =>
    page === null ? `Source ${ordre} : ${titre}` : `Source ${ordre} : ${titre}, page ${page}`,
  // Nom d'une citation web : « Source 6 : Titre, exemple.fr ».
  nomSourceWeb: (ordre: number, titre: string, domaine: string): string =>
    domaine === "" ? `Source ${ordre} : ${titre}` : `Source ${ordre} : ${titre}, ${domaine}`,
  // Document supprimé (story 3.14) : libellé de la chip et de la note, nom accessible de la citation, fermeture de la
  // note. Textes à valider : « Document supprimé » et « Fermer la note ».
  documentSupprime: "Document supprimé",
  nomSourceSupprimee: (ordre: number, titre: string): string => `Source ${ordre} : ${titre}, document supprimé`,
  fermerNote: "Fermer la note",
  // Panneau léger d'une Source web (textes à valider).
  etiquetteSourceWeb: (ordre: number): string => `Source ${ordre} · Web`,
  webSansTitre: "Page web sans titre",
  extraitWeb: "Extrait de la page web",
  extraitWebIndisponible: "Extrait indisponible.",
  extraitPartielWeb: "Extrait partiel",
  ouvrirLien: "Ouvrir",
  lienIndisponible: "Le lien de cette page n'est pas utilisable.",
  horsDesCours: "Hors des cours : information trouvée sur le web.",
  // Panneau d'extrait.
  // Nom de repli d'un Document dont le titre figé est vide.
  documentSansTitre: "Document sans titre",
  etiquetteSource: (ordre: number): string => `Source ${ordre}`,
  page: (page: number): string => `Page ${page}`,
  pageIndisponible: "Page non disponible pour ce format.",
  extraitUtilise: "Extrait utilisé pour la réponse",
  descriptionPageVisuelle: "Description générée à partir d'une page visuelle",
  extraitPartiel: "Extrait partiel du document.",
  extraitIndisponible: "Extrait indisponible.",
  documentNonTelechargeable: "Le document original n'est pas téléchargeable.",
  precedente: "Source précédente",
  suivante: "Source suivante",
  fermer: "Fermer l'extrait",
  agrandir: "Agrandir l'extrait",
  reduire: "Réduire l'extrait",
  // Image de la page citée (story 3.10). Textes à valider : « L'image de la page n'est pas disponible. » et les
  // libellés d'action. Le texte alternatif vient de `description_page` (jamais entre guillemets) ou de ce repli.
  imagePageChargement: "Chargement de l'image de la page.",
  imagePageIndisponible: "L'image de la page n'est pas disponible.",
  altImagePage: (page: number | null, nom: string): string =>
    page === null ? `Page du document ${nom}` : `Page ${page} de ${nom}`,
  reessayerImage: "Réessayer",
  agrandirImage: "Agrandir",
  retourImage: "Retour",
  zoomAvant: "Zoom avant",
  zoomArriere: "Zoom arrière",
  reinitialiserZoom: "Réinitialiser",
  zoomNiveau: (pourcent: number): string => `Zoom ${pourcent} %`,
  imageAgrandie: "Image de la page agrandie",
} as const;
