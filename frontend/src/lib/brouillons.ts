// Brouillons de saisie conservés en local (localStorage), par identifiant de Session.
// Conservés à l'expiration de la connexion, purgés à la déconnexion volontaire.
// Tout accès au stockage est protégé : un stockage indisponible ne casse jamais l'interface.

const PREFIXE = "ragsco:brouillon:";
const CLE_ACCUEIL = "accueil";

function cle(idSession?: string | null): string {
  return PREFIXE + (idSession ? idSession : CLE_ACCUEIL);
}

export function enregistrerBrouillon(idSession: string | null | undefined, texte: string): void {
  try {
    if (texte === "") window.localStorage.removeItem(cle(idSession));
    else window.localStorage.setItem(cle(idSession), texte);
  } catch {
    // Stockage indisponible ou plein : le brouillon n'est simplement pas conservé.
  }
}

export function lireBrouillon(idSession?: string | null): string | null {
  try {
    return window.localStorage.getItem(cle(idSession));
  } catch {
    return null;
  }
}

export function supprimerBrouillon(idSession?: string | null): void {
  try {
    window.localStorage.removeItem(cle(idSession));
  } catch {
    // Rien à faire.
  }
}

/** Supprime les brouillons de session (suppression de tout l'historique, story 4.8) ; le brouillon de l'Accueil est conservé. */
export function purgerBrouillonsDeSessions(): void {
  try {
    const stockage = window.localStorage;
    const aSupprimer: string[] = [];
    for (let i = 0; i < stockage.length; i++) {
      const k = stockage.key(i);
      if (k?.startsWith(PREFIXE) && k !== cle(null)) aSupprimer.push(k);
    }
    aSupprimer.forEach((k) => stockage.removeItem(k));
  } catch {
    // Rien à faire.
  }
}

/** Supprime tous les brouillons (déconnexion volontaire). */
export function purgerBrouillons(): void {
  try {
    const stockage = window.localStorage;
    const aSupprimer: string[] = [];
    for (let i = 0; i < stockage.length; i++) {
      const k = stockage.key(i);
      if (k?.startsWith(PREFIXE)) aSupprimer.push(k);
    }
    aSupprimer.forEach((k) => stockage.removeItem(k));
  } catch {
    // Rien à faire.
  }
}
