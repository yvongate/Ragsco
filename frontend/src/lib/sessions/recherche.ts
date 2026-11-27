// Recherche dans les sessions (story 4.6) : petit store de module (hors React), partagé par la barre persistante et le
// tiroir mobile, comme `liste.ts`. Le texte saisi n'est envoyé qu'après 300 ms sans frappe ; une seule requête est en vol
// (la précédente est annulée par `AbortController`) et toute réponse périmée est ignorée. Le texte de la recherche n'est
// écrit nulle part ailleurs que dans le champ et la requête (jamais dans un journal ni dans le stockage du navigateur).

import { ErreurApi } from "@/lib/api/client";
import { listerSessions, type SessionResume } from "./api";

export const DELAI_RECHERCHE_MS = 300;

export type StatutRecherche = "inactif" | "chargement" | "ok" | "erreur";
export type StatutPlusRecherche = "repos" | "chargement" | "erreur";

export interface EtatRecherche {
  /** Texte du champ (brut, tel que saisi). */
  champ: string;
  /** Texte (espaces de bord retirés) de la recherche lancée ou en cours ; nul sans recherche. */
  requete: string | null;
  statut: StatutRecherche;
  /** Résultats de `requete` (nul tant qu'aucune page n'est arrivée). */
  items: readonly SessionResume[] | null;
  suivant: string | null;
  plus: StatutPlusRecherche;
  /** Nombre de résultats de la première page, annoncé une fois aux lecteurs d'écran ; `plus` : d'autres pages existent. */
  resume: { nombre: number; plus: boolean } | null;
  /** La requête a été refusée (`422`) : message dédié, jamais de « Réessayer » (le même texte serait refusé). */
  invalide: boolean;
}

const ETAT_INITIAL: EtatRecherche = {
  champ: "",
  requete: null,
  statut: "inactif",
  items: null,
  suivant: null,
  plus: "repos",
  resume: null,
  invalide: false,
};

let etat: EtatRecherche = ETAT_INITIAL;
const abonnes = new Set<() => void>();
let minuteur: ReturnType<typeof setTimeout> | null = null;
let controleur: AbortController | null = null;
// Numéro de la dernière recherche lancée : une réponse plus ancienne est ignorée.
let sequence = 0;

function maj(partiel: Partial<EtatRecherche>): void {
  etat = { ...etat, ...partiel };
  abonnes.forEach((rappel) => rappel());
}

export function lireEtatRecherche(): EtatRecherche {
  return etat;
}

export function abonnerRecherche(rappel: () => void): () => void {
  abonnes.add(rappel);
  return () => {
    abonnes.delete(rappel);
  };
}

function interrompre(): void {
  if (minuteur !== null) clearTimeout(minuteur);
  minuteur = null;
  controleur?.abort();
  controleur = null;
  sequence += 1;
}

/** Remise à zéro (changement de compte, tests) : aucune requête ni minuteur ne survit. */
export function reinitialiserRecherche(): void {
  interrompre();
  if (etat === ETAT_INITIAL) return;
  etat = ETAT_INITIAL;
  abonnes.forEach((rappel) => rappel());
}

async function lancer(texte: string): Promise<void> {
  controleur?.abort();
  const c = new AbortController();
  controleur = c;
  const numero = ++sequence;
  maj({ requete: texte, statut: "chargement", plus: "repos", invalide: false });
  try {
    const page = await listerSessions(null, { signal: c.signal, q: texte });
    if (numero !== sequence) return;
    maj({
      statut: "ok",
      items: page.items,
      suivant: page.next_cursor,
      resume: { nombre: page.items.length, plus: page.next_cursor !== null },
    });
  } catch (e) {
    if (numero !== sequence) return;
    // Erreur : la liste précédente (non filtrée) reste affichée, avec « Réessayer » (sauf refus 422).
    maj({
      statut: "erreur",
      items: null,
      suivant: null,
      resume: null,
      invalide: e instanceof ErreurApi && e.status === 422,
    });
  }
}

/** Frappe dans le champ : la recherche part 300 ms après la dernière frappe ; un champ vide restaure la liste. */
export function saisirRecherche(texte: string, enComposition = false): void {
  const propre = texte.trim();
  if (enComposition && propre !== "") {
    // Composition IME en cours : le texte du champ suit, aucune requête n'est programmée avant `compositionend`.
    if (minuteur !== null) clearTimeout(minuteur);
    minuteur = null;
    maj({ champ: texte });
    return;
  }
  if (propre === "") {
    effacerRecherche();
    if (texte !== "") maj({ champ: texte }); // espaces seuls : conservés dans le champ, liste complète
    return;
  }
  if (minuteur !== null) clearTimeout(minuteur);
  maj({ champ: texte });
  // Retour au texte déjà recherché (requête en cours ou résultats affichés) : aucune nouvelle requête.
  if (propre === etat.requete && etat.statut !== "erreur") {
    minuteur = null;
    return;
  }
  minuteur = setTimeout(() => {
    minuteur = null;
    void lancer(propre);
  }, DELAI_RECHERCHE_MS);
}

/** Efface la recherche (bouton, Échap, champ vidé) : la liste complète revient, les requêtes en cours sont annulées. */
export function effacerRecherche(): void {
  interrompre();
  etat = { ...ETAT_INITIAL };
  abonnes.forEach((rappel) => rappel());
}

/** « Réessayer » après une erreur de recherche : même texte, sans attendre. */
export function reessayerRecherche(): void {
  const texte = etat.champ.trim();
  if (texte === "") return;
  if (minuteur !== null) clearTimeout(minuteur);
  minuteur = null;
  void lancer(texte);
}

/** « Afficher plus de sessions » avec la recherche : page suivante du même texte ; un échec garde les résultats. */
export async function chargerPlusRecherche(): Promise<void> {
  if (etat.suivant === null || etat.plus === "chargement" || etat.statut !== "ok" || etat.requete === null) return;
  const numero = sequence;
  const c = controleur ?? new AbortController();
  maj({ plus: "chargement" });
  try {
    const page = await listerSessions(etat.suivant, { signal: c.signal, q: etat.requete });
    if (numero !== sequence) return;
    const connus = new Set((etat.items ?? []).map((s) => s.id));
    maj({
      items: [...(etat.items ?? []), ...page.items.filter((s) => !connus.has(s.id))],
      suivant: page.next_cursor,
      plus: "repos",
    });
  } catch {
    if (numero !== sequence) return;
    maj({ plus: "erreur" });
  }
}

/** Renommage d'une session présente dans les résultats (optimiste, confirmation ou retour arrière). */
export function mettreAJourTitreRecherche(id: string, titre: string | null): void {
  if (!etat.items?.some((s) => s.id === id)) return;
  maj({ items: etat.items.map((s) => (s.id === id ? { ...s, titre } : s)) });
}

/** Session déclarée introuvable : retirée des résultats. */
export function retirerSessionRecherche(id: string): void {
  if (!etat.items?.some((s) => s.id === id)) return;
  maj({ items: etat.items.filter((s) => s.id !== id) });
}
