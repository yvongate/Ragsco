// Enregistrement du mode d'affichage dans le profil (PATCH /api/v1/me).
//
// « Mode local en attente » : posé au choix, levé au succès du PATCH. Tant qu'il est posé, le mode
// du profil reçu de GET /api/v1/me n'est pas appliqué (il écraserait le choix) et l'enregistrement
// est retenté au prochain /me réussi. Les PATCH sont chaînés : seul le dernier mode choisi est envoyé.

import type { components } from "@/lib/api/schema";
import { appelerApi, memoriserProfil, type Profil } from "@/lib/auth/session";
import { definirModeLocal, type ModeAffichage } from "./mode";

type CorpsMode = components["schemas"]["ModeAffichageEntree"];

// Au-delà, l'enregistrement est considéré comme échoué (le client d'API rejoue sinon jusqu'à 90 s).
export const DELAI_ENREGISTREMENT_MS = 15_000;

let modeEnAttente: ModeAffichage | null = null;
let versionChoix = 0;
let envoisEnCours = 0;
let file: Promise<unknown> = Promise.resolve();

/** Numéro du dernier choix local : à relever avant un GET /me pour détecter une réponse périmée. */
export function versionDuChoix(): number {
  return versionChoix;
}

export function reinitialiserEnregistrement(): void {
  modeEnAttente = null;
  versionChoix = 0;
  envoisEnCours = 0;
  file = Promise.resolve();
}

async function envoyer(mode: ModeAffichage): Promise<void> {
  // Un choix plus récent est déjà en file : seul le dernier mode compte.
  if (mode !== modeEnAttente) return;
  // AbortSignal.timeout n'existe pas partout : contrôleur et minuteur.
  const controleur = new AbortController();
  const minuteur = setTimeout(() => controleur.abort(), DELAI_ENREGISTREMENT_MS);
  try {
    const corps: CorpsMode = { mode_affichage: mode };
    const profil = await appelerApi<Profil>("/api/v1/me", {
      method: "PATCH",
      body: corps,
      signal: controleur.signal,
    });
    if (modeEnAttente === mode) modeEnAttente = null;
    // Le profil renvoyé met à jour le cache mémoire, sans repasser par le mode local.
    if (profil) memoriserProfil(profil);
  } finally {
    clearTimeout(minuteur);
  }
}

function enregistrer(mode: ModeAffichage): Promise<void> {
  // File vide : l'envoi part tout de suite ; sinon il attend la fin des précédents.
  const libre = envoisEnCours === 0;
  envoisEnCours++;
  const tache = libre ? envoyer(mode) : file.then(() => envoyer(mode));
  file = tache.catch(() => undefined);
  return tache.finally(() => {
    envoisEnCours--;
  });
}

/** Applique le mode aussitôt (local + cache) puis l'enregistre ; rejette si l'enregistrement échoue. */
export function choisirMode(mode: ModeAffichage): Promise<void> {
  definirModeLocal(mode);
  modeEnAttente = mode;
  versionChoix++;
  return enregistrer(mode);
}

/**
 * Mode reçu de GET /api/v1/me. Ignoré si un choix local est survenu depuis la requête
 * (`versionAvant`) ou si un choix n'est pas encore enregistré (retenté alors).
 */
export function appliquerModeDuProfil(
  profil: Pick<Profil, "mode_affichage">,
  versionAvant: number = versionChoix,
): void {
  if (versionAvant !== versionChoix) return;
  if (modeEnAttente !== null) {
    if (envoisEnCours === 0) enregistrer(modeEnAttente).catch(() => undefined);
    return;
  }
  definirModeLocal(profil.mode_affichage);
}
