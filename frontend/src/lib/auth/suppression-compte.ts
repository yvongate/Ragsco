// Suppression du compte (story 8.1) : `DELETE /api/v1/me`, puis effacement des données locales du navigateur.
// Aucun jeton, e-mail ni identifiant n'est écrit dans la console.

import { ErreurApi } from "@/lib/api/client";
import { purgerBrouillons } from "@/lib/brouillons";
import { aller } from "./navigation";
import { poserMessageConnexion } from "./message-connexion";
import { appelerApi, purgerSessionLocale } from "./session";
import { effacerRetour } from "./retour";

/** `expiree` : `401 CONNEXION_EXPIREE`, l'écran dédié a pris le relais ; `echec` : rien à afficher d'autre que le message du dialogue. */
export type ResultatSuppressionCompte = { ok: true } | { ok: false; raison: "echec" | "expiree" | "admin" };

/** `DELETE /api/v1/me` (sans corps ni paramètre ; l'identifiant vient du jeton). Aucun rejeu automatique. */
export function supprimerCompteApi(): Promise<void> {
  return appelerApi<void>("/api/v1/me", { method: "DELETE", silencieux: true, sansRejeu: true });
}

let enCours: Promise<ResultatSuppressionCompte> | null = null;

/**
 * Supprime le compte côté serveur. `503 AUTH_INDISPONIBLE` signifie que les données sont DÉJÀ effacées et que seule l'étape
 * d'authentification a échoué : un nouvel appel (idempotent, rien n'est recréé) la termine ; s'il réussit, c'est un succès.
 * Un seul appel à la fois (un double clic partage la même requête).
 */
export function supprimerCompte(): Promise<ResultatSuppressionCompte> {
  if (enCours) return enCours;
  const requete = (async (): Promise<ResultatSuppressionCompte> => {
    try {
      try {
        await supprimerCompteApi();
      } catch (e) {
        if (!(e instanceof ErreurApi && e.code === "AUTH_INDISPONIBLE")) throw e;
        await supprimerCompteApi(); // nouvel essai : termine l'étape d'authentification
      }
      return { ok: true };
    } catch (e) {
      if (e instanceof ErreurApi && e.code === "CONNEXION_EXPIREE") return { ok: false, raison: "expiree" };
      if (e instanceof ErreurApi && e.code === "ADMIN_NON_SUPPRIMABLE") return { ok: false, raison: "admin" };
      return { ok: false, raison: "echec" };
    }
  })();
  enCours = requete;
  void requete.then(() => {
    enCours = null;
  });
  return requete;
}

/** Efface les données locales du navigateur (`localStorage` entier, brouillons, retour, profil en cache) ; chaque étape est protégée. */
export function effacerDonneesLocales(): void {
  purgerBrouillons();
  effacerRetour();
  try {
    window.localStorage.clear();
  } catch {
    // Stockage indisponible : rien d'autre à effacer.
  }
}

/**
 * Après un succès : session locale révoquée (portée `local`), données locales effacées, puis retour à la page de connexion avec
 * « Votre compte a été supprimé. » (message passé par `sessionStorage`, jamais par l'URL).
 */
export async function terminerSuppressionCompte(): Promise<void> {
  await purgerSessionLocale();
  effacerDonneesLocales();
  poserMessageConnexion("COMPTE_SUPPRIME");
  aller("/");
}

/** Pour les tests : oublie la suppression en cours. */
export function reinitialiserSuppressionCompte(): void {
  enCours = null;
}
