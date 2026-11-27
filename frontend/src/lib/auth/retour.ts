// Paramètre `retour` : chemin relatif interne uniquement. Conservé à travers GitHub dans
// sessionStorage (l'URL de rappel reste exacte) et revalidé à la lecture.

const CLE = "ragsco:retour";

/** Retourne le chemin s'il est interne et sûr, sinon null. */
export function retourSur(valeur: string | null | undefined): string | null {
  if (typeof valeur !== "string" || valeur === "") return null;
  if (!valeur.startsWith("/") || valeur.startsWith("//")) return null;
  if (valeur.includes("\\")) return null;
  // Caractères de contrôle (dont tabulation, retour chariot) et DEL.
  for (let i = 0; i < valeur.length; i++) {
    const c = valeur.charCodeAt(i);
    if (c <= 0x1f || c === 0x7f) return null;
  }
  // Destinations qui ramèneraient sur la carte de connexion ou sur un callback périmé.
  const chemin = valeur.split(/[?#]/)[0];
  if (chemin === "/" || chemin === "/connexion-expiree" || chemin === "/auth" || chemin.startsWith("/auth/")) {
    return null;
  }
  return valeur;
}

export function memoriserRetour(valeur: string | null | undefined): void {
  const sur = retourSur(valeur);
  if (!sur) return;
  try {
    window.sessionStorage.setItem(CLE, sur);
  } catch {
    // Stockage indisponible : la destination par défaut sera utilisée.
  }
}

/** Lit le retour mémorisé (revalidé) sans le supprimer. */
export function lireRetour(): string | null {
  try {
    return retourSur(window.sessionStorage.getItem(CLE));
  } catch {
    return null;
  }
}

export function effacerRetour(): void {
  try {
    window.sessionStorage.removeItem(CLE);
  } catch {
    // Rien à faire.
  }
}

/** Lit puis supprime le retour mémorisé. */
export function consommerRetour(): string | null {
  const valeur = lireRetour();
  effacerRetour();
  return valeur;
}
