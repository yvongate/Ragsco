// Navigation complète (rechargement) hors composants React ; remplaçable dans les tests.

export function aller(url: string): void {
  window.location.assign(url);
}
