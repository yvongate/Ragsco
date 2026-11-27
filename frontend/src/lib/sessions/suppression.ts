// Suppression d'une session (story 4.7) et de tout l'historique (story 4.8). Aucun retrait optimiste avant la réponse : le
// dialogue de confirmation reste ouvert (et la ligne dans la liste) tant que le serveur n'a pas répondu, pour pouvoir
// afficher l'échec et rester réessayable ; à la réponse, la fermeture du dialogue, le retrait de la ligne et le toast
// suivent dans le même tour. Ni titre ni contenu n'est écrit ailleurs que dans les états affichés.

import { ErreurApi } from "@/lib/api/client";
import { purgerBrouillonsDeSessions, supprimerBrouillon } from "@/lib/brouillons";
import { TEXTES_LISTE_SESSIONS, TEXTES_PARAMETRES } from "@/lib/messages";
import { supprimerHistoriqueApi, supprimerSessionApi } from "./api";
import { arreterGeneration, lireEtatEnvoi, oublierEnvois } from "./envoi";
import { annoncerListe, retirerSession, viderListe } from "./liste";
import { effacerRecherche, retirerSessionRecherche } from "./recherche";

/** `expiree` : `401 CONNEXION_EXPIREE`, l'écran de la story 1.6 a pris le relais (aucun message dans le dialogue). */
export type ResultatSuppression = { ok: true } | { ok: false; raison: "echec" | "expiree" };

const enCours = new Map<string, Promise<ResultatSuppression>>();

function echec(e: unknown): ResultatSuppression {
  return { ok: false, raison: e instanceof ErreurApi && e.code === "CONNEXION_EXPIREE" ? "expiree" : "echec" };
}

/**
 * Supprime la session côté serveur. Quand le même navigateur est en train d'en générer la Réponse, la lecture du flux est
 * d'abord interrompue (`AbortController`), sans panne affichée, puis `DELETE` part. `404 SESSION_INTROUVABLE` vaut succès
 * (la session n'existe déjà plus). Deux appels simultanés pour la même session partagent la même requête.
 */
export function supprimerSession(id: string): Promise<ResultatSuppression> {
  const existante = enCours.get(id);
  if (existante) return existante;
  if (lireEtatEnvoi().sessionId === id) arreterGeneration();
  const requete = (async (): Promise<ResultatSuppression> => {
    try {
      await supprimerSessionApi(id);
    } catch (e) {
      if (!(e instanceof ErreurApi && e.code === "SESSION_INTROUVABLE")) return echec(e);
    }
    return { ok: true };
  })();
  enCours.set(id, requete);
  void requete.then(() => enCours.delete(id));
  return requete;
}

/** Après un succès : la ligne disparaît de la liste et des résultats, le brouillon de la session est effacé, le toast s'affiche. */
export function appliquerSuppressionSession(id: string): void {
  retirerSession(id);
  retirerSessionRecherche(id);
  supprimerBrouillon(id);
  oublierEnvois(id);
  annoncerListe(TEXTES_LISTE_SESSIONS.supprimee);
}

let historiqueEnCours: Promise<ResultatSuppression> | null = null;

/** `DELETE /api/v1/me/sessions` : tout ou rien côté serveur ; rien n'est modifié ici avant le succès. */
export function supprimerHistorique(): Promise<ResultatSuppression> {
  if (historiqueEnCours) return historiqueEnCours;
  arreterGeneration();
  const requete = (async (): Promise<ResultatSuppression> => {
    try {
      await supprimerHistoriqueApi();
    } catch (e) {
      return echec(e);
    }
    return { ok: true };
  })();
  historiqueEnCours = requete;
  void requete.then(() => {
    historiqueEnCours = null;
  });
  return requete;
}

/** Après un succès : liste vidée (état vide), recherche effacée, brouillons de session supprimés (celui de l'Accueil est conservé), toast. */
export function appliquerSuppressionHistorique(): void {
  viderListe();
  effacerRecherche();
  purgerBrouillonsDeSessions();
  annoncerListe(TEXTES_PARAMETRES.historiqueSupprime);
}

/** Pour les tests : oublie les suppressions en cours. */
export function reinitialiserSuppressions(): void {
  enCours.clear();
  historiqueEnCours = null;
}
