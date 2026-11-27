// Client du tableau de bord, des statistiques et des garde-fous (stories 6.4, 6.6 et 6.7). Jeton géré par `appelerApi`. Les types viennent du schéma
// généré : aucun champ de contenu de Session ni d'identité d'Étudiant n'y existe.

import type { components } from "@/lib/api/schema";
import { appelerApi } from "@/lib/auth/session";

export type TableauDeBord = components["schemas"]["TableauDeBord"];
export type Statistiques = components["schemas"]["Statistiques"];
export type GardeFous = components["schemas"]["GardeFous"];
export type BlocGardeFous = components["schemas"]["BlocGardeFous"];
export type PointJour = components["schemas"]["PointJour"];
export type DocumentRecent = components["schemas"]["DocumentRecent"];
export type Periode = 7 | 30;

/** Le tableau de bord est chargé une fois (série de 30 jours) ; la période de 7 jours en est la fin (voir `fin7Jours`). */
export function lireTableauDeBord(signal?: AbortSignal): Promise<TableauDeBord> {
  return appelerApi<TableauDeBord>("/api/v1/admin/tableau-de-bord?periode=30", { signal });
}

export function lireStatistiques(periode: Periode, signal?: AbortSignal): Promise<Statistiques> {
  return appelerApi<Statistiques>(`/api/v1/admin/statistiques?periode=${periode}`, { signal });
}

/** Déclenchements agrégés des garde-fous (story 6.7) : comptes seulement, aucun texte, aucun identifiant. */
export function lireGardeFous(periode: Periode, signal?: AbortSignal): Promise<GardeFous> {
  return appelerApi<GardeFous>(`/api/v1/admin/garde-fous?periode=${periode}`, { signal });
}

/** Les 7 derniers jours d'une série de 30 : identiques à la série de 7 jours du serveur (mêmes zéros explicites). */
export function serieSurPeriode(serie: PointJour[], periode: Periode): PointJour[] {
  return periode === 7 ? serie.slice(-7) : serie;
}
