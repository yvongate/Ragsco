// Client des Documents : liste, matières, envoi du fichier par XMLHttpRequest (seul moyen d'obtenir la
// progression). Jamais de cookie ; jeton lu par `jetonCourant`, renouvelé une seule fois sur
// `401 CONNEXION_EXPIREE` ; annulation par `AbortSignal`. Aucun jeton ni nom de fichier en console.

import { ErreurApi } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { appelerApi, signalerConnexionExpiree } from "@/lib/auth/session";
import { clientSupabase, jetonCourant } from "@/lib/auth/supabase";

export type DocumentListe = components["schemas"]["DocumentReponse"];
export type PageDocuments = components["schemas"]["DocumentListe"];
export type Matiere = components["schemas"]["MatiereReponse"];
export type TriDocuments = "nom" | "matiere" | "importe_le" | "statut";
export type SensTri = "asc" | "desc";

export const DELAI_ENVOI_MS = 10 * 60 * 1000; // 10 minutes
export const TAILLE_MAX_OCTETS = 25 * 1024 * 1024;
export const LONGUEUR_MAX_DESCRIPTION = 500;
export const LONGUEUR_MAX_NOM = 200;
export const LONGUEUR_MAX_MATIERE = 100;

export interface ParametresListe {
  tri: TriDocuments;
  sens: SensTri;
  q: string;
  cursor?: string | null;
  signal?: AbortSignal;
  /** Actualisation de fond : le premier échec est remonté sans rejeu interne. */
  sansRejeu?: boolean;
}

/** Le curseur est opaque : transmis tel quel, jamais interprété. */
export function listerDocuments({ tri, sens, q, cursor, signal, sansRejeu }: ParametresListe): Promise<PageDocuments> {
  const params = new URLSearchParams({ tri, sens });
  if (q.trim()) params.set("q", q.trim());
  if (cursor) params.set("cursor", cursor);
  return appelerApi<PageDocuments>(`/api/v1/admin/documents?${params.toString()}`, { signal, sansRejeu });
}

export function listerMatieres(signal?: AbortSignal): Promise<Matiere[]> {
  return appelerApi<Matiere[]>("/api/v1/admin/matieres", { signal });
}

/** Relance l'indexation d'un Document en échec : `202` et le Document renvoyé (`en_attente`). */
export function relancerIndexation(id: string, signal?: AbortSignal): Promise<DocumentListe> {
  return appelerApi<DocumentListe>(`/api/v1/admin/documents/${encodeURIComponent(id)}/indexation`, {
    method: "POST",
    signal,
  });
}

// --- Détail, modification, Matières et passages en quarantaine (story 2.7) ---

export type DocumentDetail = components["schemas"]["DocumentDetail"];
export type PassageQuarantaine = components["schemas"]["PassageEnQuarantaine"];
export type PassagesQuarantaine = components["schemas"]["PassagesEnQuarantaine"];
export type ModificationDocument = components["schemas"]["ModificationDocument"];

const cheminDocument = (id: string) => `/api/v1/admin/documents/${encodeURIComponent(id)}`;

export interface OptionsDetail {
  signal?: AbortSignal;
  /** Actualisation de fond : le premier échec est remonté sans rejeu interne. */
  sansRejeu?: boolean;
}

export function obtenirDocument(id: string, { signal, sansRejeu }: OptionsDetail = {}): Promise<DocumentDetail> {
  return appelerApi<DocumentDetail>(cheminDocument(id), { signal, sansRejeu });
}

/** `matiere` est le NOM de la Matière (existante ou créée) ; seuls les champs fournis sont modifiés. */
export function modifierDocument(id: string, corps: ModificationDocument): Promise<DocumentDetail> {
  return appelerApi<DocumentDetail>(cheminDocument(id), { method: "PATCH", body: corps });
}

export function renommerMatiere(id: string, nom: string): Promise<Matiere> {
  return appelerApi<Matiere>(`/api/v1/admin/matieres/${encodeURIComponent(id)}`, { method: "PATCH", body: { nom } });
}

export function listerPassagesQuarantaine(id: string, signal?: AbortSignal): Promise<PassagesQuarantaine> {
  return appelerApi<PassagesQuarantaine>(`${cheminDocument(id)}/passages-en-quarantaine`, { signal });
}

export function autoriserPassage(id: string, passageId: string): Promise<DocumentDetail> {
  return appelerApi<DocumentDetail>(`${cheminDocument(id)}/passages/${encodeURIComponent(passageId)}/autoriser`, {
    method: "POST",
  });
}

export function retirerPassage(id: string, passageId: string): Promise<DocumentDetail> {
  return appelerApi<DocumentDetail>(`${cheminDocument(id)}/passages/${encodeURIComponent(passageId)}`, {
    method: "DELETE",
  });
}

/** Supprime définitivement le Document (story 2.8) : `204` sans corps ; idempotent tant que la suppression dure. */
export function supprimerDocument(id: string): Promise<void> {
  return appelerApi<void>(cheminDocument(id), { method: "DELETE" });
}

export class ErreurImport extends ErreurApi {
  readonly documentId?: string;
  /** `details.format_detecte` d'un `415` (`docx` ou `pptx`) ; absent pour tout autre format. */
  readonly formatDetecte?: string;

  constructor(code: string, status: number, documentId?: string, formatDetecte?: string) {
    super(code, status);
    this.name = "ErreurImport";
    this.documentId = documentId;
    this.formatDetecte = formatDetecte;
  }
}

export interface DonneesImport {
  fichier: File;
  nom: string;
  matiere: string;
  categorie: string;
  description: string;
}

export interface OptionsEnvoi {
  surProgression?: (pourcentage: number) => void;
  signal?: AbortSignal;
  /**
   * Sur `401 CONNEXION_EXPIREE` persistant, ne pas ouvrir l'écran de connexion expirée : l'erreur est
   * seulement remontée (import par lot : l'appelant suspend le lot et conserve les lignes).
   */
  sansRedirection?: boolean;
}

export function codeDepuisStatut(statut: number): string {
  if (statut === 401) return "CONNEXION_EXPIREE";
  if (statut === 409) return "DOUBLON";
  if (statut === 413) return "FICHIER_TROP_VOLUMINEUX";
  if (statut === 415) return "FORMAT_NON_PRIS_EN_CHARGE";
  if (statut === 422) return "FICHIER_REFUSE";
  if (statut >= 500) return "SERVICE_INDISPONIBLE";
  return "ERREUR_INCONNUE"; // 400, 403, autres : message générique
}

function lireErreur(xhr: XMLHttpRequest): ErreurImport {
  let code: string | undefined;
  let documentId: string | undefined;
  let formatDetecte: string | undefined;
  try {
    const corps: unknown = JSON.parse(xhr.responseText);
    if (corps && typeof corps === "object") {
      const c = corps as { code?: unknown; details?: { document_id?: unknown; format_detecte?: unknown } | null };
      if (typeof c.code === "string") code = c.code;
      if (typeof c.details?.document_id === "string") documentId = c.details.document_id;
      if (typeof c.details?.format_detecte === "string") formatDetecte = c.details.format_detecte;
    }
  } catch {
    // Corps illisible : le code se déduit du statut.
  }
  return new ErreurImport(code ?? codeDepuisStatut(xhr.status), xhr.status, documentId, formatDetecte);
}

function envoyerUneFois(donnees: DonneesImport, jeton: string | null, options: OptionsEnvoi): Promise<DocumentListe> {
  return new Promise((resolve, reject) => {
    const racine = process.env.NEXT_PUBLIC_API_URL;
    if (!racine) return reject(new ErreurApi("CONFIG_API_MANQUANTE", 0));
    const { signal } = options;
    if (signal?.aborted) return reject(signal.reason);

    const formulaire = new FormData();
    formulaire.append("fichier", donnees.fichier, donnees.fichier.name);
    formulaire.append("nom", donnees.nom);
    formulaire.append("matiere", donnees.matiere);
    formulaire.append("categorie", donnees.categorie);
    if (donnees.description.trim()) formulaire.append("description", donnees.description);

    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${racine}/api/v1/admin/documents`);
    xhr.withCredentials = false;
    xhr.timeout = DELAI_ENVOI_MS;
    xhr.setRequestHeader("Accept", "application/json");
    if (jeton) xhr.setRequestHeader("Authorization", `Bearer ${jeton}`);

    const surAnnulation = () => xhr.abort();
    const nettoyer = () => signal?.removeEventListener("abort", surAnnulation);
    signal?.addEventListener("abort", surAnnulation, { once: true });

    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && e.total > 0) {
        options.surProgression?.(Math.min(100, Math.round((e.loaded / e.total) * 100)));
      }
    };
    xhr.onload = () => {
      nettoyer();
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          const document: unknown = JSON.parse(xhr.responseText);
          if (!document || typeof document !== "object" || typeof (document as { id?: unknown }).id !== "string") {
            throw new Error("forme");
          }
          options.surProgression?.(100);
          resolve(document as DocumentListe);
        } catch {
          reject(new ErreurApi("REPONSE_INVALIDE", xhr.status));
        }
      } else reject(lireErreur(xhr));
    };
    xhr.onerror = () => {
      nettoyer();
      reject(new ErreurImport("SERVICE_INDISPONIBLE", 0));
    };
    xhr.ontimeout = xhr.onerror;
    xhr.onabort = () => {
      nettoyer();
      reject(signal?.reason ?? new DOMException("Envoi annulé", "AbortError"));
    };
    xhr.send(formulaire);
  });
}

export const estExpiration = (e: unknown) => e instanceof ErreurApi && e.status === 401 && e.code === "CONNEXION_EXPIREE";

/** Envoie le PDF ; sur `401 CONNEXION_EXPIREE`, renouvelle le jeton une fois puis rejoue. */
export async function envoyerDocument(donnees: DonneesImport, options: OptionsEnvoi = {}): Promise<DocumentListe> {
  let jeton: string | null = null;
  try {
    jeton = await jetonCourant();
  } catch {
    jeton = null;
  }
  try {
    return await envoyerUneFois(donnees, jeton, options);
  } catch (e) {
    if (!estExpiration(e)) throw e;
    let nouveau: string | null = null;
    try {
      const { data, error } = await clientSupabase().auth.refreshSession();
      if (!error) nouveau = data.session?.access_token ?? null;
    } catch {
      nouveau = null;
    }
    if (nouveau) {
      try {
        return await envoyerUneFois(donnees, nouveau, options);
      } catch (e2) {
        if (!estExpiration(e2)) throw e2;
      }
    }
    if (!options.sansRedirection) await signalerConnexionExpiree();
    throw e;
  }
}
