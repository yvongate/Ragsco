// Mode d'affichage (clair, sombre, système) : application sur <html>, cache local et suivi du système.
// Module sans dépendance vers l'authentification : utilisable par le script de pré-hydratation
// (version chaîne ci-dessous), la coquille et la page Paramètres.

export type ModeAffichage = "clair" | "sombre" | "systeme";

export const MODES: readonly ModeAffichage[] = ["clair", "sombre", "systeme"];
export const CLE_CACHE_MODE = "ragsco.mode-affichage";
const REQUETE_SOMBRE = "(prefers-color-scheme: dark)";

export function estMode(valeur: unknown): valeur is ModeAffichage {
  return valeur === "clair" || valeur === "sombre" || valeur === "systeme";
}

/** Vrai si le mode donne un rendu sombre (`systeme` suit `prefers-color-scheme`). */
export function estSombre(mode: ModeAffichage): boolean {
  if (mode === "sombre") return true;
  if (mode === "clair") return false;
  try {
    return typeof window !== "undefined" && window.matchMedia(REQUETE_SOMBRE).matches;
  } catch {
    return false;
  }
}

/** Pose ou retire la classe `dark` sur <html>. */
export function appliquerMode(mode: ModeAffichage): void {
  if (typeof document === "undefined") return;
  document.documentElement.classList.toggle("dark", estSombre(mode));
}

// --- Cache local (clé dédiée, tolérant à l'indisponibilité du stockage) ---

export function lireModeCache(): ModeAffichage | null {
  try {
    const valeur = window.localStorage.getItem(CLE_CACHE_MODE);
    return estMode(valeur) ? valeur : null;
  } catch {
    return null;
  }
}

export function memoriserModeCache(mode: ModeAffichage): void {
  try {
    window.localStorage.setItem(CLE_CACHE_MODE, mode);
  } catch {
    // Stockage indisponible : le mode reste appliqué pour la page courante.
  }
}

/**
 * Script en ligne exécuté avant l'hydratation (nonce de la CSP posé par le layout racine) :
 * lit le cache et pose la classe `dark` sans flash. Sans cache ou valeur inconnue : système.
 */
export const SCRIPT_PRE_HYDRATATION =
  `(function(){try{var m=null;try{m=localStorage.getItem(${JSON.stringify(CLE_CACHE_MODE)})}catch(e){}` +
  `var d=m==="sombre"||(m!=="clair"&&window.matchMedia(${JSON.stringify(REQUETE_SOMBRE)}).matches);` +
  `document.documentElement.classList.toggle("dark",d)}catch(e){}})()`;

// --- Magasin du mode courant (useSyncExternalStore) ---

let modeCourant: ModeAffichage | null = null;
const abonnes = new Set<() => void>();
let suiviSysteme: MediaQueryList | null = null;

function notifier(): void {
  abonnes.forEach((f) => f());
}

export function lireMode(): ModeAffichage {
  if (modeCourant === null) modeCourant = lireModeCache() ?? "systeme";
  return modeCourant;
}

export function modeParDefautServeur(): ModeAffichage {
  return "systeme";
}

export function abonnerMode(rappel: () => void): () => void {
  abonnes.add(rappel);
  return () => {
    abonnes.delete(rappel);
  };
}

/** Applique le mode, le met en cache et prévient les abonnés (aucun appel réseau). */
export function definirModeLocal(mode: ModeAffichage): void {
  modeCourant = mode;
  memoriserModeCache(mode);
  appliquerMode(mode);
  notifier();
}

/** Réinitialise l'état en mémoire (tests). */
export function reinitialiserMode(): void {
  modeCourant = null;
  arreterSuiviSysteme();
}

function surChangementSysteme(): void {
  if (lireMode() === "systeme") appliquerMode("systeme");
}

/** Applique le mode connu et suit `prefers-color-scheme` en direct. Retourne la fonction d'arrêt. */
export function demarrerSuiviSysteme(): () => void {
  arreterSuiviSysteme();
  appliquerMode(lireMode());
  try {
    suiviSysteme = window.matchMedia(REQUETE_SOMBRE);
    suiviSysteme.addEventListener("change", surChangementSysteme);
  } catch {
    suiviSysteme = null;
  }
  return arreterSuiviSysteme;
}

function arreterSuiviSysteme(): void {
  suiviSysteme?.removeEventListener("change", surChangementSysteme);
  suiviSysteme = null;
}
