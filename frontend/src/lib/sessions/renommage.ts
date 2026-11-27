// Renommage d'une session (story 4.5) : mise à jour optimiste du titre dans la liste et dans les résultats de recherche,
// envoi de `PATCH /api/v1/sessions/{id}` puis confirmation, retour arrière ou retrait de la ligne. Les renommages d'une
// même session sont mis en file : le dernier envoi l'emporte (un renommage encore en attente est abandonné quand un
// suivant arrive, deux validations rapides n'envoient donc que la dernière valeur) et l'ordre côté serveur est celui des
// envois. Le titre n'est écrit nulle part ailleurs que dans les états affichés (jamais dans un journal).

import { ErreurApi } from "@/lib/api/client";
import { TEXTES_LISTE_SESSIONS } from "@/lib/messages";
import { renommerSessionApi } from "./api";
import { annoncerListe, lireEtatListe, mettreAJourTitre, retirerSession } from "./liste";
import { lireEtatRecherche, mettreAJourTitreRecherche, retirerSessionRecherche } from "./recherche";

export type ResultatRenommage =
  | { ok: true }
  | { ok: false; raison: "echec" | "introuvable" | "remplace" };

/** Dernier numéro de renommage demandé par session. */
const derniere = new Map<string, number>();
/** Fin du dernier renommage de la session (file). */
const chaines = new Map<string, Promise<ResultatRenommage>>();
/** Dernier titre connu du serveur (restauré en cas d'échec). */
const confirmes = new Map<string, string | null>();

function titreAffiche(id: string): string | null {
  const dansListe = lireEtatListe().items.find((s) => s.id === id);
  if (dansListe) return dansListe.titre;
  return lireEtatRecherche().items?.find((s) => s.id === id)?.titre ?? null;
}

function appliquer(id: string, titre: string | null): void {
  mettreAJourTitre(id, titre);
  mettreAJourTitreRecherche(id, titre);
}

async function executer(id: string, titre: string, numero: number): Promise<ResultatRenommage> {
  if (derniere.get(id) !== numero) return { ok: false, raison: "remplace" };
  try {
    const session = await renommerSessionApi(id, titre);
    confirmes.set(id, session.titre);
    if (derniere.get(id) !== numero) return { ok: false, raison: "remplace" };
    appliquer(id, session.titre);
    annoncerListe(TEXTES_LISTE_SESSIONS.renomme);
    return { ok: true };
  } catch (e) {
    if (derniere.get(id) !== numero) return { ok: false, raison: "remplace" };
    if (e instanceof ErreurApi && e.code === "SESSION_INTROUVABLE") {
      retirerSession(id);
      retirerSessionRecherche(id);
      annoncerListe(TEXTES_LISTE_SESSIONS.sessionInexistante);
      return { ok: false, raison: "introuvable" };
    }
    appliquer(id, confirmes.get(id) ?? null); // titre précédent restauré, le champ reste ouvert côté composant
    return { ok: false, raison: "echec" };
  }
}

/**
 * Renomme la session : le titre s'affiche aussitôt, puis la requête part (hors rafale). `titre` est déjà normalisé par
 * l'appelant (espaces réduits, 1 à 80 caractères) ; le serveur le normalise de toute façon et sa valeur fait foi.
 */
export function renommerSession(id: string, titre: string): Promise<ResultatRenommage> {
  const numero = (derniere.get(id) ?? 0) + 1;
  derniere.set(id, numero);
  if (!confirmes.has(id)) confirmes.set(id, titreAffiche(id));
  appliquer(id, titre);
  const precedent = chaines.get(id) ?? Promise.resolve<ResultatRenommage>({ ok: true });
  const courant = precedent.then(() => executer(id, titre, numero));
  chaines.set(id, courant);
  void courant.then(() => {
    if (chaines.get(id) !== courant) return;
    chaines.delete(id);
    derniere.delete(id);
    confirmes.delete(id);
  });
  return courant;
}

/** Pour les tests : oublie les renommages en cours. */
export function reinitialiserRenommages(): void {
  derniere.clear();
  chaines.clear();
  confirmes.clear();
}
