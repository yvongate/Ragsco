// Textes de l'import de plusieurs fichiers (story 2.9). Jamais le `message` du serveur ; vouvoiement,
// sans « ! » ni emoji. Les messages d'erreur d'import par code restent dans `documents.ts`.

export const TEXTES_IMPORT_LOT = {
  zoneTitre: "Zone de dépôt de fichiers",
  zoneRepos: "Glissez-déposez vos fichiers PDF ici",
  zoneSurvol: "Déposez vos fichiers ici",
  zoneOu: "ou",
  choisir: "Choisir des fichiers",
  aide: (taille: number, limite: number) => `PDF, ${taille} Mo au plus, ${limite} fichiers à la fois.`,
  dossiers: "Les dossiers ne sont pas pris en charge. Déposez des fichiers.",
  limite: (limite: number) => `Vous pouvez importer ${limite} fichiers à la fois.`,
  aucunFichier: "Aucun fichier choisi.",
  appliquerATous: "Appliquer la Matière et la Catégorie du premier fichier à tous",
  retirer: "Retirer",
  retirerFichier: (nom: string) => `Retirer : ${nom}`,
  reessayerFichier: (nom: string) => `Réessayer : ${nom}`,
  importerN: (n: number) => (n <= 0 ? "Importer des documents" : n === 1 ? "Importer 1 document" : `Importer ${n} documents`),
  enAttente: "En attente d'envoi",
  importe: "Importé",
  envoiProgression: (nom: string, pourcentage: number) => `Envoi de ${nom} : ${pourcentage} %`,
  attendreFin: "Attendez la fin de l'envoi en cours.",
  enCoursLot: "Import en cours…",
  suspendu: "Votre connexion a expiré. L'import est suspendu et vos saisies sont conservées.",
} as const;

// Contrôles faits dans le navigateur, sans appel serveur (le serveur reste la référence).
export const MESSAGES_LOT = {
  DOUBLON_DANS_LE_LOT: "Ce fichier est déjà dans la liste.",
} as const;

export function messagePourLot(code: string): string | undefined {
  return Object.hasOwn(MESSAGES_LOT, code) ? MESSAGES_LOT[code as keyof typeof MESSAGES_LOT] : undefined;
}

const pluriel = (n: number, singulier: string, plurielForme: string) => `${n} ${n > 1 ? plurielForme : singulier}`;

/** Annonce unique de fin de lot : « 4 documents importés, 1 échec ». */
export function resumeLot(importes: number, echecs: number): string {
  const ok = importes > 0 ? pluriel(importes, "document importé", "documents importés") : "Aucun document importé";
  return echecs > 0 ? `${ok}, ${pluriel(echecs, "échec", "échecs")}` : ok;
}
