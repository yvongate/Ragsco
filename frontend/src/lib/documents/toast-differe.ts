// Message à afficher par la page suivante après une navigation (« Document supprimé » est annoncé sur la
// liste quand la suppression a lieu depuis le détail). Variable de module : elle survit à la navigation
// côté client et n'est jamais persistée (un rechargement complet l'efface).

let message: string | null = null;

export function deposerToastDiffere(texte: string): void {
  message = texte;
}

/** Lit puis efface le message déposé (une seule lecture). */
export function retirerToastDiffere(): string | null {
  const m = message;
  message = null;
  return m;
}
