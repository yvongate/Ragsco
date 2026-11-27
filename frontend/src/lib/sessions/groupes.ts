// Regroupement des sessions par date (story 4.1) : jours CALENDAIRES du fuseau du navigateur, jamais des tranches de
// 24 heures (un changement d'heure ne décale aucune session). Fonction pure : `maintenant` est injecté.

export type CleGroupe = "aujourdhui" | "hier" | "septJours" | "plusAncien";

export const ORDRE_GROUPES: readonly CleGroupe[] = ["aujourdhui", "hier", "septJours", "plusAncien"];

/** Numéro du jour calendaire local (même valeur pour toutes les heures d'une journée, 23 h ou 25 h comprises). */
function numeroDeJour(date: Date): number {
  return Math.floor(Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) / 86_400_000);
}

/**
 * Groupe d'une date de mise à jour : même jour local = « aujourdhui », veille = « hier », 2 à 7 jours en arrière
 * = « septJours », au-delà = « plusAncien ». Une date dans le futur (horloges décalées) compte comme aujourd'hui.
 */
export function groupeDe(maj: Date, maintenant: Date): CleGroupe {
  const ecart = numeroDeJour(maintenant) - numeroDeJour(maj);
  if (ecart <= 0) return "aujourdhui";
  if (ecart === 1) return "hier";
  if (ecart <= 7) return "septJours";
  return "plusAncien";
}

/** Sessions réparties dans l'ordre reçu ; un groupe sans session est absent du résultat. Date illisible : « plusAncien ». */
export function grouperParDate<T extends { maj_le: string }>(
  sessions: readonly T[],
  maintenant: Date,
): { cle: CleGroupe; sessions: T[] }[] {
  const parGroupe = new Map<CleGroupe, T[]>();
  for (const session of sessions) {
    const date = new Date(session.maj_le);
    const cle = Number.isNaN(date.getTime()) ? "plusAncien" : groupeDe(date, maintenant);
    parGroupe.set(cle, [...(parGroupe.get(cle) ?? []), session]);
  }
  return ORDRE_GROUPES.filter((cle) => parGroupe.has(cle)).map((cle) => ({ cle, sessions: parGroupe.get(cle)! }));
}
