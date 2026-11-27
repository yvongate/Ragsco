// Client d'API du frontend : jeton injectable, jamais de cookie, délai d'attente de 8 s
// (bandeau « Réveil du serveur… »), rejeu des requêtes idempotentes toutes les 3 s jusqu'à 90 s.

import type { operations } from "./schema";

export const DELAI_REVEIL_MS = 8_000;
export const INTERVALLE_REJEU_MS = 3_000;
export const DUREE_MAX_MS = 90_000;

/** Erreur typée : porte le code applicatif (chaîne), jamais le `message` du serveur. */
export class ErreurApi extends Error {
  readonly code: string;
  readonly status: number;
  readonly retryAfter?: number;

  constructor(code: string, status: number, retryAfter?: number) {
    super(code);
    this.name = "ErreurApi";
    this.code = code;
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

// --- Jeton de session (injectable ; l'authentification arrive à la story 1.4) ---

export type FournisseurDeJeton = () => string | null | undefined | Promise<string | null | undefined>;

let fournisseurDeJeton: FournisseurDeJeton = () => null;

export function definirFournisseurDeJeton(fournisseur: FournisseurDeJeton): void {
  fournisseurDeJeton = fournisseur;
}

async function lireJeton(): Promise<string | null | undefined> {
  try {
    return await fournisseurDeJeton();
  } catch {
    // Fournisseur en échec : requête sans en-tête Authorization.
    return null;
  }
}

// --- État d'attente publié vers le bandeau ---

export type EtatAttente = "repos" | "reveil" | "indisponible";

interface Suivi {
  etat: "attente" | "reveil" | "indisponible";
  relancer?: () => void;
}

const suivis = new Map<symbol, Suivi>();
const abonnes = new Set<() => void>();
let etatCourant: EtatAttente = "repos";

function recalculer(): void {
  let suivant: EtatAttente = "repos";
  for (const s of suivis.values()) {
    // « indisponible » prime : « Réessayer » doit rester visible.
    if (s.etat === "indisponible") {
      suivant = "indisponible";
      break;
    }
    if (s.etat === "reveil") suivant = "reveil";
  }
  if (suivant !== etatCourant) {
    etatCourant = suivant;
    abonnes.forEach((f) => f());
  }
}

export function abonnerEtatAttente(rappel: () => void): () => void {
  abonnes.add(rappel);
  return () => {
    abonnes.delete(rappel);
  };
}

export function lireEtatAttente(): EtatAttente {
  return etatCourant;
}

/** Relance les requêtes en attente d'un clic sur « Réessayer ». */
export function relancerRequetes(): void {
  for (const s of [...suivis.values()]) s.relancer?.();
}

// --- Limite de débit hors envoi (story 5.3) ---
// Un `429 RATE_LIMITED` reçu par `requete` (liste des Sessions, historique, Paramètres…) est publié ici pour le toast
// « Trop de demandes en peu de temps… » ; la requête n'est JAMAIS rejouée par le client (l'Étudiant relance lui-même, après
// `retry_after`), et l'écran garde son contenu. L'envoi d'une question a son propre bandeau (store d'envoi) ; la création de
// profil à la connexion garde le message de la story 1.4.

export interface SignalLimiteDebit {
  /** Change à chaque `429` : le toast repart. */
  id: number;
  retryAfter: number | null;
}

let signalLimite: SignalLimiteDebit | null = null;
const abonnesLimite = new Set<() => void>();

export function abonnerLimiteDebit(rappel: () => void): () => void {
  abonnesLimite.add(rappel);
  return () => {
    abonnesLimite.delete(rappel);
  };
}

export function lireLimiteDebit(): SignalLimiteDebit | null {
  return signalLimite;
}

function signalerLimiteDebit(retryAfter: number | undefined): void {
  signalLimite = { id: (signalLimite?.id ?? 0) + 1, retryAfter: retryAfter ?? null };
  abonnesLimite.forEach((f) => f());
}

// --- Requêtes ---

export interface OptionsRequete {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
  /** Appel de fond : pas d'état d'indisponibilité, l'échec est seulement remonté à l'appelant. */
  silencieux?: boolean;
  /** Pas de rejeu automatique : le premier échec est remonté (l'appelant gère sa propre cadence). */
  sansRejeu?: boolean;
}

const CODES_INDISPONIBLE = new Set(["SERVICE_INDISPONIBLE", "AUTH_INDISPONIBLE"]);
const STATUTS_INDISPONIBLE = new Set([502, 503, 504]);

function estIdempotente(methode: string, chemin: string): boolean {
  if (methode === "GET" || methode === "PATCH") return true;
  return methode === "POST" && chemin.split("?")[0] === "/api/v1/me";
}

function leverSiAnnule(signal?: AbortSignal): void {
  if (signal?.aborted) throw signal.reason;
}

function attendre(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(signal.reason);
    const surAnnulation = () => {
      clearTimeout(minuteur);
      reject(signal?.reason);
    };
    const minuteur = setTimeout(() => {
      signal?.removeEventListener("abort", surAnnulation);
      resolve();
    }, ms);
    signal?.addEventListener("abort", surAnnulation, { once: true });
  });
}

async function lireErreur(reponse: Response): Promise<ErreurApi> {
  let code: string | undefined;
  let retryAfter: number | undefined;
  try {
    const corps: unknown = await reponse.json();
    if (corps && typeof corps === "object") {
      const c = corps as { code?: unknown; retry_after?: unknown };
      if (typeof c.code === "string") code = c.code;
      if (typeof c.retry_after === "number") retryAfter = c.retry_after;
    }
  } catch {
    // Corps absent ou illisible : le code se déduit du statut.
  }
  if (!code) code = STATUTS_INDISPONIBLE.has(reponse.status) ? "SERVICE_INDISPONIBLE" : "ERREUR_INCONNUE";
  return new ErreurApi(code, reponse.status, retryAfter);
}

/** Une tentative ; retourne la réponse, ou null si la connexion échoue ou dépasse l'échéance. */
async function tenter(
  url: string,
  init: RequestInit,
  echeance: number,
  signalAppelant?: AbortSignal,
): Promise<Response | null> {
  leverSiAnnule(signalAppelant);
  const controleur = new AbortController();
  const surAnnulation = () => controleur.abort();
  signalAppelant?.addEventListener("abort", surAnnulation, { once: true });
  const minuteur = setTimeout(() => controleur.abort(), Math.max(0, echeance - Date.now()));
  try {
    return await fetch(url, { ...init, signal: controleur.signal });
  } catch {
    leverSiAnnule(signalAppelant);
    return null;
  } finally {
    clearTimeout(minuteur);
    signalAppelant?.removeEventListener("abort", surAnnulation);
  }
}

export async function requete<T = unknown>(chemin: string, options: OptionsRequete = {}): Promise<T> {
  leverSiAnnule(options.signal);
  const racine = process.env.NEXT_PUBLIC_API_URL;
  if (!racine) throw new ErreurApi("CONFIG_API_MANQUANTE", 0);

  const methode = options.method ?? "GET";
  const idempotente = estIdempotente(methode, chemin);
  const url = `${racine}${chemin}`;
  const id = Symbol("requete");
  const suivi: Suivi = { etat: "attente" };
  suivis.set(id, suivi);

  try {
    for (;;) {
      const echeance = Date.now() + DUREE_MAX_MS;
      const minuteurReveil = setTimeout(() => {
        suivi.etat = "reveil";
        recalculer();
      }, DELAI_REVEIL_MS);

      try {
        for (;;) {
          leverSiAnnule(options.signal);
          // Jeton relu à chaque tentative : il peut avoir été renouvelé entre deux rejeux.
          const jeton = await lireJeton();
          const entetes: Record<string, string> = { Accept: "application/json" };
          if (jeton) entetes.Authorization = `Bearer ${jeton}`;
          const init: RequestInit = { method: methode, headers: entetes, credentials: "omit" };
          if (options.body !== undefined) {
            entetes["Content-Type"] = "application/json";
            init.body = JSON.stringify(options.body);
          }

          const reponse = await tenter(url, init, echeance, options.signal);
          if (reponse?.ok) {
            // Première réponse du serveur : le bandeau disparaît.
            if (reponse.status === 204) return undefined as T;
            try {
              return (await reponse.json()) as T;
            } catch {
              throw new ErreurApi("REPONSE_INVALIDE", reponse.status);
            }
          }
          const erreur = reponse ? await lireErreur(reponse) : new ErreurApi("SERVICE_INDISPONIBLE", 0);
          // Limite de débit (jamais rejouée : `RATE_LIMITED` n'est pas une indisponibilité) : toast, sauf appel de fond et connexion.
          if (erreur.status === 429 && erreur.code === "RATE_LIMITED" && !options.silencieux && !(methode === "POST" && chemin.split("?")[0] === "/api/v1/me")) {
            signalerLimiteDebit(erreur.retryAfter);
          }
          const indisponible =
            !reponse || STATUTS_INDISPONIBLE.has(erreur.status) || CODES_INDISPONIBLE.has(erreur.code);
          // Erreur applicative, ou requête non idempotente : jamais rejouée.
          if (!indisponible || !idempotente || options.sansRejeu) throw erreur;
          if (Date.now() >= echeance) {
            if (options.silencieux) throw erreur;
            break;
          }
          await attendre(Math.min(INTERVALLE_REJEU_MS, echeance - Date.now()), options.signal);
        }
      } finally {
        clearTimeout(minuteurReveil);
      }

      // 90 s écoulées : message d'indisponibilité ; la requête repart au clic sur « Réessayer ».
      await new Promise<void>((resolve, reject) => {
        const signal = options.signal;
        if (signal?.aborted) return reject(signal.reason);
        const surAnnulation = () => reject(signal?.reason);
        signal?.addEventListener("abort", surAnnulation, { once: true });
        suivi.relancer = () => {
          signal?.removeEventListener("abort", surAnnulation);
          resolve();
        };
        suivi.etat = "indisponible";
        recalculer();
      });
      suivi.relancer = undefined;
      suivi.etat = "reveil";
      recalculer();
    }
  } finally {
    suivis.delete(id);
    recalculer();
  }
}

export interface OptionsFlux {
  body: unknown;
  signal?: AbortSignal;
}

/**
 * Ouvre un flux `text/event-stream` en POST par `fetch` (jamais `EventSource`) avec le jeton Bearer du
 * client. Pas de délai d'attente ni de rejeu : l'envoi d'une question n'est jamais rejoué ici. Une
 * réponse JSON d'erreur AVANT le flux (401, 404, 409, 422, 503…) est levée en `ErreurApi` ; l'appelant lit
 * ensuite le corps avec `lireEvenements`.
 */
export async function ouvrirFlux(chemin: string, options: OptionsFlux): Promise<ReadableStream<Uint8Array>> {
  leverSiAnnule(options.signal);
  const racine = process.env.NEXT_PUBLIC_API_URL;
  if (!racine) throw new ErreurApi("CONFIG_API_MANQUANTE", 0);
  const jeton = await lireJeton();
  leverSiAnnule(options.signal);
  const entetes: Record<string, string> = { Accept: "text/event-stream" };
  // Sans corps (régénération, story 3.12) : ni `Content-Type` ni corps.
  if (options.body !== undefined) entetes["Content-Type"] = "application/json";
  if (jeton) entetes.Authorization = `Bearer ${jeton}`;
  let reponse: Response;
  try {
    reponse = await fetch(`${racine}${chemin}`, {
      method: "POST",
      headers: entetes,
      credentials: "omit",
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: options.signal,
    });
  } catch {
    leverSiAnnule(options.signal);
    throw new ErreurApi("SERVICE_INDISPONIBLE", 0);
  }
  if (!reponse.ok) throw await lireErreur(reponse);
  if (!reponse.body) throw new ErreurApi("REPONSE_INVALIDE", reponse.status);
  return reponse.body;
}

/** Échéance d'une image de page (connexion et lecture du corps) : au-delà, l'état passe en erreur. */
export const DELAI_IMAGE_MS = 20_000;
/** Types d'image acceptés (jamais svg ni gif : le serveur ne sert que du WebP). */
const TYPES_IMAGE = new Set(["image/webp", "image/png", "image/jpeg"]);
/** Taille maximale refusée AVANT la lecture du corps (le backend plafonne à 8 Mio). */
export const TAILLE_IMAGE_MAX_OCTETS = 12 * 1024 * 1024;

/**
 * GET d'une image (story 3.10) avec le jeton Bearer du client : une balise `img` ne peut pas envoyer l'en-tête.
 * Le corps est lu en `Blob` (l'appelant en fait une URL d'objet LOCALE, jamais une URL partageable). Pas de rejeu
 * ni de bandeau : l'échec est remonté (404 `IMAGE_INTROUVABLE`, 401, réseau, délai, 503 ; `ErreurApi`).
 * `cache: "no-store"` : l'image d'une page citée ne reste pas dans le cache HTTP du navigateur ; compromis
 * assumé : Précédent/Suivant la retélécharge.
 */
export async function requeteImage(chemin: string, options: { signal?: AbortSignal } = {}): Promise<Blob> {
  leverSiAnnule(options.signal);
  const racine = process.env.NEXT_PUBLIC_API_URL;
  if (!racine) throw new ErreurApi("CONFIG_API_MANQUANTE", 0);
  const jeton = await lireJeton();
  leverSiAnnule(options.signal);
  const entetes: Record<string, string> = { Accept: "image/webp" };
  if (jeton) entetes.Authorization = `Bearer ${jeton}`;
  const controleur = new AbortController();
  const surAnnulation = () => controleur.abort();
  options.signal?.addEventListener("abort", surAnnulation, { once: true });
  const minuteur = setTimeout(() => controleur.abort(), DELAI_IMAGE_MS);
  try {
    let reponse: Response;
    try {
      reponse = await fetch(`${racine}${chemin}`, {
        method: "GET",
        headers: entetes,
        credentials: "omit",
        cache: "no-store",
        signal: controleur.signal,
      });
    } catch {
      leverSiAnnule(options.signal);
      throw new ErreurApi("SERVICE_INDISPONIBLE", 0);
    }
    if (!reponse.ok) throw await lireErreur(reponse);
    const type = (reponse.headers.get("content-type") ?? "").split(";")[0].trim().toLowerCase();
    const taille = Number(reponse.headers.get("content-length") ?? "0");
    if (!TYPES_IMAGE.has(type) || (Number.isFinite(taille) && taille > TAILLE_IMAGE_MAX_OCTETS)) {
      throw new ErreurApi("REPONSE_INVALIDE", reponse.status);
    }
    try {
      return await reponse.blob();
    } catch {
      leverSiAnnule(options.signal);
      throw new ErreurApi("SERVICE_INDISPONIBLE", 0);
    }
  } finally {
    clearTimeout(minuteur);
    options.signal?.removeEventListener("abort", surAnnulation);
  }
}

type CorpsSante =operations["health_health_get"]["responses"][200]["content"]["application/json"];

/** Appel de fond au chargement : réveille le serveur, n'affiche jamais d'erreur. */
export function verifierSante(signal?: AbortSignal): Promise<CorpsSante> {
  return requete<CorpsSante>("/health", { signal, silencieux: true });
}
