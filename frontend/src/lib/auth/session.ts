// Session locale (Supabase), profil en cache, appels d'API avec gestion de l'expiration
// et déconnexion. Aucun jeton, e-mail ni identifiant n'est écrit dans la console.

import { ErreurApi, ouvrirFlux, requete, requeteImage, type OptionsFlux, type OptionsRequete } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { purgerBrouillons } from "@/lib/brouillons";
import { aller } from "./navigation";
import { effacerRetour, memoriserRetour } from "./retour";
import { clientSupabase } from "./supabase";

export type Profil = components["schemas"]["ProfilReponse"];
export type Role = Profil["role"];

export const CHEMIN_CONNEXION_EXPIREE = "/connexion-expiree";

// --- Profil en cache (mémoire seulement : jamais écrit dans un stockage) ---

let profilEnCache: Profil | null = null;

const abonnes = new Set<() => void>();

function prevenir(): void {
  abonnes.forEach((rappel) => rappel());
}

/** S'abonne aux changements du profil en cache ; renvoie la fonction de désabonnement. */
export function abonnerProfil(rappel: () => void): () => void {
  abonnes.add(rappel);
  return () => {
    abonnes.delete(rappel);
  };
}

export function memoriserProfil(profil: Profil): void {
  profilEnCache = profil;
  prevenir();
}

export function lireProfilEnCache(): Profil | null {
  return profilEnCache;
}

export function purgerProfil(): void {
  profilEnCache = null;
  prevenir();
}

/** Destination par défaut selon le rôle. */
export function espacePourRole(role: Role): string {
  return role === "administrateur" ? "/admin" : "/accueil";
}

// --- Session locale ---

/** Révoque la session locale (portée `local`, les autres appareils ne sont pas touchés). */
export async function purgerSessionLocale(): Promise<void> {
  purgerProfil();
  try {
    await clientSupabase().auth.signOut({ scope: "local" });
  } catch {
    // Échec réseau ou configuration : la purge locale du profil est déjà faite.
  }
}

/** Déconnexion volontaire : session locale, profil et brouillons purgés, retour à `/`. */
export async function deconnecter(): Promise<void> {
  await purgerSessionLocale();
  purgerBrouillons();
  effacerRetour();
  aller("/");
}

/** Changer de compte : déconnexion locale, brouillons et retour purgés, retour à `/`. */
export async function changerDeCompte(): Promise<void> {
  await purgerSessionLocale();
  purgerBrouillons();
  effacerRetour();
  aller("/");
}

function cheminCourant(): string {
  return window.location.pathname + window.location.search;
}

let expirationEnCours: Promise<void> | null = null;

/** Connexion expirée : session locale purgée SANS toucher aux brouillons, écran dédié. Idempotent (appels simultanés). */
export function signalerConnexionExpiree(): Promise<void> {
  if (expirationEnCours) return expirationEnCours;
  expirationEnCours = (async () => {
    try {
      memoriserRetour(cheminCourant());
      await purgerSessionLocale();
      aller(CHEMIN_CONNEXION_EXPIREE);
    } finally {
      expirationEnCours = null;
    }
  })();
  return expirationEnCours;
}

function estExpiration(e: unknown): e is ErreurApi {
  return e instanceof ErreurApi && e.status === 401 && e.code === "CONNEXION_EXPIREE";
}

/**
 * Appel d'API authentifié. Sur `401 CONNEXION_EXPIREE`, le jeton est renouvelé une fois
 * (`refreshSession`) puis la requête est rejouée ; en cas d'échec, l'écran de connexion
 * expirée est affiché.
 */
export function appelerApi<T = unknown>(chemin: string, options: OptionsRequete = {}): Promise<T> {
  return avecRenouvellement(() => requete<T>(chemin, options));
}

/**
 * Même gestion de `401 CONNEXION_EXPIREE` pour l'ouverture d'un flux (story 3.5). Une demande annulée (`options.signal`)
 * ne déclenche jamais l'écran de connexion expirée. `sansEcran` (rejeu d'une question affichée, story 3.13) : le renouvellement
 * est tenté, mais en cas d'échec aucune redirection n'a lieu : l'erreur est remontée à l'appelant, qui affiche « Se reconnecter ».
 */
export function appelerFlux(
  chemin: string,
  options: OptionsFlux,
  { sansEcran = false }: { sansEcran?: boolean } = {},
): Promise<ReadableStream<Uint8Array>> {
  return avecRenouvellement(() => ouvrirFlux(chemin, options), options.signal, sansEcran);
}

/** Même gestion de `401 CONNEXION_EXPIREE` pour le chargement d'une image (story 3.10) ; annulable. */
export function appelerImage(chemin: string, options: { signal?: AbortSignal } = {}): Promise<Blob> {
  return avecRenouvellement(() => requeteImage(chemin, options), options.signal);
}

// Un seul renouvellement de jeton à la fois : deux requêtes en 401 simultanées partagent le même.
let renouvellementEnCours: Promise<boolean> | null = null;

function renouveler(): Promise<boolean> {
  if (!renouvellementEnCours) {
    renouvellementEnCours = (async () => {
      try {
        const { data, error } = await clientSupabase().auth.refreshSession();
        return !error && !!data.session;
      } catch {
        return false;
      } finally {
        renouvellementEnCours = null;
      }
    })();
  }
  return renouvellementEnCours;
}

async function avecRenouvellement<T>(appel: () => Promise<T>, signal?: AbortSignal, sansEcran = false): Promise<T> {
  try {
    return await appel();
  } catch (e) {
    // Requête annulée entre-temps : aucun renouvellement ni déconnexion pour une demande abandonnée.
    if (!estExpiration(e) || signal?.aborted) throw e;
    const renouvelee = await renouveler();
    if (signal?.aborted) throw e;
    if (renouvelee) {
      try {
        return await appel();
      } catch (e2) {
        if (!estExpiration(e2) || signal?.aborted) throw e2;
      }
    }
    if (!sansEcran) await signalerConnexionExpiree();
    throw e;
  }
}
