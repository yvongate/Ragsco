// Logique pure de l'import par lot (story 2.9) : limite, contrôles locaux par ligne, extraction des
// fichiers d'un dépôt (dossiers et éléments non fichiers écartés), propagation « Matière et Catégorie
// du premier fichier ». Aucun appel réseau ici.

import { formatBureautiqueParExtension, TEXTES_IMPORT_LOT } from "@/lib/messages";
import { LONGUEUR_MAX_NOM, TAILLE_MAX_OCTETS } from "./api";
import { nomSansExtension } from "./format";

/** Nombre maximal de fichiers par lot (valeur de départ de configuration du frontend ; le serveur n'en dépend pas). */
export const LIMITE_FICHIERS_PAR_LOT = 10;

/** Valeur du sélecteur de Matière pour « Créer une matière ». */
export const MATIERE_NOUVELLE = "__creer__";

export interface ErreurLigne {
  code: string;
  documentId?: string;
  formatDetecte?: string;
}

export type EtatLigne = "prete" | "file" | "envoi" | "importe" | "erreur";

export interface LigneLot {
  cle: string;
  fichier: File;
  nom: string;
  nomModifie: boolean;
  matiere: string;
  nouvelleMatiere: string;
  categorie: string;
  description: string;
  touches: Record<string, boolean>;
  /** Champs saisis à la main : jamais écrasés par « Appliquer à tous ». */
  modifie: { matiere: boolean; categorie: boolean };
  etat: EtatLigne;
  progression: number;
  erreur: ErreurLigne | null;
}

export interface DepotExtrait {
  fichiers: File[];
  dossiers: number;
}

// --- Dépôt ---

/** Vrai si le glissement contient au moins un fichier (texte et liens sont ignorés). */
export function contientDesFichiers(transfert: DataTransfer | null | undefined): boolean {
  if (!transfert) return false;
  return Array.from(transfert.types ?? []).includes("Files");
}

/**
 * Fichiers d'un dépôt. À appeler de façon synchrone dans le gestionnaire `drop` : les éléments ne sont
 * plus lisibles ensuite. Un élément qui n'est pas un fichier est ignoré ; un dossier est compté (message).
 */
export function extraireDepot(transfert: DataTransfer): DepotExtrait {
  const fichiers: File[] = [];
  let dossiers = 0;
  const elements = transfert.items ? Array.from(transfert.items) : [];
  if (elements.length > 0) {
    for (const element of elements) {
      if (element.kind !== "file") continue;
      const entree = typeof element.webkitGetAsEntry === "function" ? element.webkitGetAsEntry() : null;
      if (entree?.isDirectory) {
        dossiers++;
        continue;
      }
      const fichier = element.getAsFile();
      if (fichier) fichiers.push(fichier);
    }
  }
  // Aucun fichier lu dans les éléments (et aucun dossier) : repli sur la liste de fichiers.
  if (fichiers.length === 0 && dossiers === 0) fichiers.push(...Array.from(transfert.files ?? []));
  return { fichiers, dossiers };
}

// --- Lignes ---

let compteur = 0;

export function creerLigne(fichier: File): LigneLot {
  compteur += 1;
  return {
    cle: `ligne-${compteur}`,
    fichier,
    nom: nomSansExtension(fichier.name).slice(0, LONGUEUR_MAX_NOM),
    nomModifie: false,
    matiere: "",
    nouvelleMatiere: "",
    categorie: "",
    description: "",
    touches: {},
    modifie: { matiere: false, categorie: false },
    etat: "prete",
    progression: 0,
    erreur: null,
  };
}

/** Lignes verrouillées : dans un envoi en cours ou déjà importées. */
export const estVerrouillee = (l: LigneLot) => l.etat === "file" || l.etat === "envoi" || l.etat === "importe";

export const matiereFinale = (l: Pick<LigneLot, "matiere" | "nouvelleMatiere">) =>
  (l.matiere === MATIERE_NOUVELLE ? l.nouvelleMatiere : l.matiere).trim();

export const estComplete = (l: LigneLot) => l.nom.trim() !== "" && matiereFinale(l) !== "" && l.categorie !== "";

const cleDoublon = (f: File) => `${f.size}\u0000${f.name}`;

/**
 * Contrôle local d'une ligne : format (Word et PowerPoint avant le reste), extension hors liste, taille,
 * puis doublon (même nom et même taille) avec une ligne PRÉCÉDENTE du lot.
 */
export function erreurLocale(ligne: LigneLot, lignes: LigneLot[]): ErreurLigne | null {
  const f = ligne.fichier;
  const format = formatBureautiqueParExtension(f.name);
  if (format) return { code: "FORMAT_NON_PRIS_EN_CHARGE", formatDetecte: format };
  if (!/\.pdf$/i.test(f.name)) return { code: "FORMAT_NON_PRIS_EN_CHARGE" };
  if (f.size > TAILLE_MAX_OCTETS) return { code: "FICHIER_TROP_VOLUMINEUX" };
  const cle = cleDoublon(f);
  for (const autre of lignes) {
    if (autre.cle === ligne.cle) break;
    if (cleDoublon(autre.fichier) === cle) return { code: "DOUBLON_DANS_LE_LOT" };
  }
  return null;
}

// Un refus qui se reproduirait à l'identique n'est pas relançable ; le reste peut l'être.
const CODES_DEFINITIFS = new Set(["DOUBLON", "FICHIER_TROP_VOLUMINEUX", "FORMAT_NON_PRIS_EN_CHARGE", "FICHIER_REFUSE"]);
export const estRelancable = (erreur: ErreurLigne | null) => erreur !== null && !CODES_DEFINITIFS.has(erreur.code);

/** Ligne à envoyer : valide, complète, jamais importée, sans refus définitif du serveur. */
export function estEnvoyable(ligne: LigneLot, lignes: LigneLot[]): boolean {
  if (ligne.etat !== "prete" && !(ligne.etat === "erreur" && estRelancable(ligne.erreur))) return false;
  return erreurLocale(ligne, lignes) === null && estComplete(ligne);
}

/**
 * Recopie la Matière et la Catégorie de la première ligne sur les autres lignes dont le champ n'a pas été
 * saisi à la main : rejouée à chaque changement de la première ligne, donc une saisie en cours (« R »,
 * « Ré »…) est suivie caractère par caractère et la valeur finale est celle de la première ligne.
 */
export function propager(lignes: LigneLot[]): LigneLot[] {
  if (lignes.length < 2) return lignes;
  const [premiere, ...autres] = lignes;
  return [
    premiere,
    ...autres.map((l) => {
      if (estVerrouillee(l)) return l;
      const suivante: LigneLot = {
        ...l,
        matiere: l.modifie.matiere ? l.matiere : premiere.matiere,
        nouvelleMatiere: l.modifie.matiere ? l.nouvelleMatiere : premiere.nouvelleMatiere,
        categorie: l.modifie.categorie ? l.categorie : premiere.categorie,
      };
      return suivante.matiere === l.matiere &&
        suivante.nouvelleMatiere === l.nouvelleMatiere &&
        suivante.categorie === l.categorie
        ? l
        : suivante;
    }),
  ];
}

/** Ajoute un dépôt au lot (limite, dossiers) ; renvoie les lignes et les avis à afficher. */
export function ajouterAuLot(
  lignes: LigneLot[],
  depot: DepotExtrait,
  appliquerATous: boolean,
): { lignes: LigneLot[]; avis: string[] } {
  const avis: string[] = [];
  if (depot.dossiers > 0) avis.push(TEXTES_IMPORT_LOT.dossiers);
  // Les lignes déjà importées (lot suspendu) ne comptent pas dans la limite des nouveaux fichiers.
  const place = Math.max(0, LIMITE_FICHIERS_PAR_LOT - lignes.filter((l) => l.etat !== "importe").length);
  if (depot.fichiers.length > place) avis.push(TEXTES_IMPORT_LOT.limite(LIMITE_FICHIERS_PAR_LOT));
  const suite = [...lignes, ...depot.fichiers.slice(0, place).map(creerLigne)];
  return { lignes: appliquerATous ? propager(suite) : suite, avis };
}
