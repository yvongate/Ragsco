// Client des comptes Étudiants (stories 6.2 et 6.3) : liste paginée par curseur opaque, changement d'accès.
// Jeton géré par `appelerApi` ; jamais d'adresse, de nom ni de texte de recherche en console.

import type { components } from "@/lib/api/schema";
import { appelerApi } from "@/lib/auth/session";

export type CompteEtudiant = components["schemas"]["CompteReponse"];
export type PageEtudiants = components["schemas"]["CompteListe"];
export type TriEtudiants = "adresse" | "derniere_connexion";
export type SensTri = "asc" | "desc";

export const LONGUEUR_MAX_RECHERCHE = 100;

export interface ParametresEtudiants {
  tri: TriEtudiants;
  sens: SensTri;
  q: string;
  curseur?: string | null;
  signal?: AbortSignal;
}

/** Le curseur est opaque : transmis tel quel, jamais interprété. */
export function listerEtudiants({ tri, sens, q, curseur, signal }: ParametresEtudiants): Promise<PageEtudiants> {
  const params = new URLSearchParams({ tri, sens });
  if (q.trim()) params.set("q", q.trim());
  if (curseur) params.set("curseur", curseur);
  return appelerApi<PageEtudiants>(`/api/v1/admin/etudiants?${params.toString()}`, { signal });
}

/** `PUT .../acces` : seul le booléen `actif` est envoyé ; renvoie la ligne à jour. Idempotent côté serveur. */
export function changerAcces(id: string, actif: boolean): Promise<CompteEtudiant> {
  return appelerApi<CompteEtudiant>(`/api/v1/admin/etudiants/${encodeURIComponent(id)}/acces`, {
    method: "PUT",
    body: { actif },
  });
}
