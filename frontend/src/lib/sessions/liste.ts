// Liste des sessions de la barre latérale (story 4.1) : petit store de module (hors React), partagé par la barre
// persistante et le tiroir mobile, comme `envoi.ts`. Une seule requête de chargement par propriétaire ; la liste est
// remise à zéro quand le profil change (autre compte dans le même onglet).

import { listerSessions, type SessionResume } from "./api";
import { reinitialiserRecherche } from "./recherche";

export type StatutListe = "initial" | "chargement" | "ok" | "erreur";
export type StatutPlus = "repos" | "chargement" | "erreur";

export interface EtatListe {
  proprietaire: string | null;
  statut: StatutListe;
  items: readonly SessionResume[];
  /** Curseur de la page suivante ; nul à la dernière page. */
  suivant: string | null;
  plus: StatutPlus;
  /** Dernière erreur de chargement (initial) : code `ErreurApi` ou « ERREUR_INCONNUE ». */
  erreur: unknown;
  /** Sessions que l'API a déclarées introuvables (story 4.2) : jamais actives, retirées à chaque rechargement de la liste. */
  introuvables: readonly string[];
  /** Dernière annonce visuelle et vocale (toast `role="status"`, story 4.5) ; `id` change à chaque message. */
  annonce: { message: string; id: number } | null;
}

const ETAT_INITIAL: EtatListe = { proprietaire: null, statut: "initial", items: [], suivant: null, plus: "repos", erreur: null, introuvables: [], annonce: null };

let etat: EtatListe = ETAT_INITIAL;
// Incrémenté à chaque remise à zéro : une réponse arrivée après un changement de propriétaire est ignorée.
let generation = 0;
// Relecture demandée pendant le chargement initial (la question a pu être enregistrée après le départ de la requête).
let relectureDemandee = false;
// Numéro de la dernière relecture : une réponse plus ancienne arrivée après une plus récente est ignorée.
let sequenceRelecture = 0;
const abonnes = new Set<() => void>();

function maj(partiel: Partial<EtatListe>): void {
  etat = { ...etat, ...partiel };
  abonnes.forEach((rappel) => rappel());
}

function sansIntrouvables(items: readonly SessionResume[]): SessionResume[] {
  return etat.introuvables.length === 0 ? [...items] : items.filter((s) => !etat.introuvables.includes(s.id));
}

/**
 * La page `/session/{id}` a reçu `404 SESSION_INTROUVABLE` (session supprimée depuis un autre appareil, ou jamais la
 * sienne) : aucune ligne n'est marquée active pour cet identifiant et, s'il figure dans la liste locale, la ligne est
 * retirée au prochain rechargement de la liste (première page, page suivante ou relecture).
 */
export function signalerSessionIntrouvable(id: string): void {
  if (etat.introuvables.includes(id)) return;
  maj({ introuvables: [...etat.introuvables, id] });
}

/** Remplace le titre d'une session de la liste (renommage optimiste, confirmation ou retour arrière). */
export function mettreAJourTitre(id: string, titre: string | null): void {
  if (!etat.items.some((s) => s.id === id)) return;
  maj({ items: etat.items.map((s) => (s.id === id ? { ...s, titre } : s)) });
}

/** Retire une session de la liste (déclarée introuvable). */
export function retirerSession(id: string): void {
  if (!etat.items.some((s) => s.id === id)) return;
  maj({ items: etat.items.filter((s) => s.id !== id) });
}

/** Vide la liste (tout l'historique supprimé, story 4.8) : état « Vos sessions apparaîtront ici. », plus de page suivante. */
export function viderListe(): void {
  if (etat.statut === "initial" || etat.statut === "chargement") {
    // Chargement en cours : sa réponse (d'avant la suppression) est ignorée, la liste est relue ensuite.
    generation += 1;
    maj({ statut: "ok", items: [], suivant: null, plus: "repos", erreur: null });
    return;
  }
  maj({ items: [], suivant: null, plus: "repos" });
}

/** Annonce un message court (toast `role="status"` de la coquille). */
export function annoncerListe(message: string): void {
  maj({ annonce: { message, id: (etat.annonce?.id ?? 0) + 1 } });
}

export function lireEtatListe(): EtatListe {
  return etat;
}

export function abonnerListe(rappel: () => void): () => void {
  abonnes.add(rappel);
  return () => {
    abonnes.delete(rappel);
  };
}

/** Pour les tests : retour à l'état initial. */
export function reinitialiserListe(): void {
  reinitialiserRecherche();
  generation += 1;
  relectureDemandee = false;
  etat = ETAT_INITIAL;
  abonnes.forEach((rappel) => rappel());
}

async function chargerPremierePage(g: number): Promise<void> {
  maj({ statut: "chargement", erreur: null });
  try {
    const page = await listerSessions();
    if (g !== generation) return;
    maj({ statut: "ok", items: sansIntrouvables(page.items), suivant: page.next_cursor, plus: "repos", erreur: null });
    if (relectureDemandee) {
      relectureDemandee = false;
      actualiserListe();
    }
  } catch (e) {
    if (g !== generation) return;
    maj({ statut: "erreur", erreur: e });
  }
}

/** Charge la première page pour ce propriétaire (une fois) ; un autre propriétaire vide d'abord la liste. */
export function initialiserListe(proprietaire: string): void {
  if (etat.proprietaire !== proprietaire) {
    reinitialiserRecherche();
    generation += 1;
    relectureDemandee = false;
    // Un signal reçu avant la première initialisation (propriétaire encore inconnu) est conservé.
    etat = {
      ...ETAT_INITIAL,
      proprietaire,
      introuvables: etat.proprietaire === null ? etat.introuvables : [],
      annonce: etat.proprietaire === null ? etat.annonce : null,
    };
    abonnes.forEach((rappel) => rappel());
  }
  if (etat.statut === "initial") void chargerPremierePage(generation);
}

/** « Réessayer » après l'échec du chargement initial : même requête, squelettes à nouveau. */
export function rechargerListe(): void {
  if (etat.proprietaire === null || etat.statut === "chargement") return;
  void chargerPremierePage(generation);
}

/** « Afficher plus de sessions » : page suivante par curseur, ajoutée à la fin ; un échec garde la liste. */
export async function chargerPlus(): Promise<void> {
  if (etat.suivant === null || etat.plus === "chargement" || etat.statut !== "ok") return;
  const g = generation;
  maj({ plus: "chargement" });
  try {
    const page = await listerSessions(etat.suivant);
    if (g !== generation) return;
    const connus = new Set(etat.items.map((s) => s.id));
    maj({
      items: sansIntrouvables([...etat.items, ...page.items.filter((s) => !connus.has(s.id))]),
      suivant: page.next_cursor,
      plus: "repos",
    });
  } catch {
    if (g !== generation) return;
    maj({ plus: "erreur" });
  }
}

/**
 * Relecture en arrière-plan après l'enregistrement d'une question (ou d'une régénération) : la première page remplace
 * le début de la liste (nouvelle session en tête, session reprise remontée), les sessions déjà chargées au-delà sont
 * conservées avec leur curseur. Ne bloque rien, n'affiche aucune erreur et ne fait rien si la liste n'est pas
 * chargée (elle le sera à l'affichage de la barre).
 */
export function actualiserListe(): void {
  if (etat.statut === "chargement") relectureDemandee = true;
  if (etat.statut !== "ok") return;
  const g = generation;
  const numero = ++sequenceRelecture;
  void (async () => {
    try {
      const page = await listerSessions();
      if (g !== generation || numero !== sequenceRelecture || etat.statut !== "ok") return;
      const recus = new Set(page.items.map((s) => s.id));
      const premiere = sansIntrouvables(page.items);
      const limite = page.items.length > 0 ? Date.parse(page.items[page.items.length - 1].maj_le) : null;
      // Sessions déjà chargées, absentes de la première page et plus anciennes que sa dernière ligne.
      const suite = etat.items.filter((s) => !recus.has(s.id) && (limite === null || Date.parse(s.maj_le) <= limite));
      maj({
        items: sansIntrouvables([...premiere, ...suite]),
        suivant: suite.length > 0 ? etat.suivant : page.next_cursor,
      });
    } catch {
      // Silencieux : la liste actuelle reste affichée.
    }
  })();
}
