// Lecture de la conversation pour l'affichage (story 3.12) : réponses visibles de l'historique et
// remplacement visuel par les régénérations locales. Fonctions pures, sans React.

import type { MessageSession } from "./api";
import type { EnvoiLocal } from "./envoi";
import { estRefus } from "./refus";

/** Délais (ms) avant chacun des nouveaux essais de relecture après une régénération échouée. Modifiable par les tests. */
export const DELAIS_RELECTURE_MS: number[] = [1000, 3000, 6000];

/** Élément affiché de l'historique : une question, ou LA Réponse visible d'une question. */
export type ElementHistorique =
  | { type: "question"; message: MessageSession }
  | {
      type: "reponse";
      /** Réponse affichée (évaluée, copiée). */
      message: MessageSession;
      /** Identifiants de toutes les réponses visibles de la question, dans l'ordre : le dernier est celui de la Session à régénérer. */
      ids: readonly string[];
      /** Une régénération plus récente a échoué (`erreur`) : son message d'erreur s'affiche APRÈS cette réponse, qui reste visible. */
      erreurApres: boolean;
    };

/**
 * Plusieurs réponses visibles pour une même question quand des régénérations échouent (A `ok`, B `erreur`, C
 * `erreur` : le serveur ne masque que sur un résultat final non `erreur`). Règle d'affichage, une seule réponse par question :
 *  - la dernière réponse n'est pas en `erreur` : elle seule ;
 *  - sinon la dernière réponse non `erreur` reste affichée, suivie du message d'erreur de la régénération échouée ;
 *  - aucune réponse non `erreur` : la dernière (erreur) seule.
 */
export function reduireHistorique(messages: readonly MessageSession[]): {
  elements: ElementHistorique[];
  dernierId: string | null;
} {
  const elements: ElementHistorique[] = [];
  let groupe: MessageSession[] = [];
  const vider = () => {
    if (groupe.length === 0) return;
    const derniere = groupe[groupe.length - 1];
    const ids = groupe.map((m) => m.id);
    const ancienne = derniere.statut === "erreur" ? [...groupe].reverse().find((m) => m.statut !== "erreur") : undefined;
    if (ancienne) elements.push({ type: "reponse", message: ancienne, ids, erreurApres: true });
    else elements.push({ type: "reponse", message: derniere, ids, erreurApres: false });
    groupe = [];
  };
  for (const m of messages) {
    if (m.role === "utilisateur") {
      vider();
      elements.push({ type: "question", message: m });
    } else groupe.push(m);
  }
  vider();
  const assistants = messages.filter((m) => m.role === "assistant");
  return { elements, dernierId: assistants.length > 0 ? assistants[assistants.length - 1].id : null };
}

/**
 * Régénération locale qui remplace la Réponse visée : du contenu est arrivé (premier jeton, reprise, retrait ou fin) et le flux
 * n'a pas échoué. Tant qu'elle n'a rien produit, ou si elle échoue, l'ancienne Réponse reste affichée.
 */
export function supplante(e: EnvoiLocal): boolean {
  return !!e.remplaceMessageId && e.codePanne === null && !e.interrompue && (e.texte !== "" || e.etapes.some((x) => x.etape === "reprise") || e.retiree || e.fin !== null);
}

/** Identifiants des messages dont l'affichage est remplacé par une régénération locale. */
export function ciblesSupplantees(envois: readonly EnvoiLocal[]): ReadonlySet<string> {
  const cibles = new Set<string>();
  for (const e of envois) if (e.remplaceMessageId && supplante(e)) cibles.add(e.remplaceMessageId);
  return cibles;
}

/**
 * Dernier envoi local qui porte la Réponse la plus récente : une question (même en échec : plus aucune réponse
 * antérieure n'est la dernière de la Session) ou une régénération qui a remplacé sa cible. Une régénération échouée ou
 * en attente ne compte pas : la Réponse qu'elle devait remplacer reste la dernière.
 */
export function derniereReponseLocale(envois: readonly EnvoiLocal[]): EnvoiLocal | null {
  for (let i = envois.length - 1; i >= 0; i--) {
    const e = envois[i];
    // Question refusée par un garde-fou (story 5.3) : pas de Réponse, elle ne masque pas « Régénérer » de la précédente.
    if (estRefus(e.codePanne)) continue;
    if (!e.remplaceMessageId || supplante(e)) return e;
  }
  return null;
}
