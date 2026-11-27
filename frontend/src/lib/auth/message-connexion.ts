// Message à afficher sur la carte de connexion après un retour en erreur. Passé par
// sessionStorage (jamais par l'URL) et consommé à la première lecture.

export type MessageConnexion = "echec" | "EMAIL_ABSENT" | "RATE_LIMITED" | "COMPTE_SUPPRIME";

const CLE = "ragsco:message-connexion";
const VALEURS: readonly string[] = ["echec", "EMAIL_ABSENT", "RATE_LIMITED", "COMPTE_SUPPRIME"];

export function poserMessageConnexion(message: MessageConnexion): void {
  try {
    window.sessionStorage.setItem(CLE, message);
  } catch {
    // Stockage indisponible : la carte s'affiche sans message.
  }
}

export function consommerMessageConnexion(): MessageConnexion | null {
  try {
    const valeur = window.sessionStorage.getItem(CLE);
    window.sessionStorage.removeItem(CLE);
    return valeur && VALEURS.includes(valeur) ? (valeur as MessageConnexion) : null;
  } catch {
    return null;
  }
}
