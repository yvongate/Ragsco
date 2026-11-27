// Client des Sessions (story 3.4) : lecture de la conversation. Types générés depuis OpenAPI.

import type { components } from "@/lib/api/schema";
import { appelerApi, appelerFlux } from "@/lib/auth/session";

export type MessageSession = components["schemas"]["MessageReponse"];
export type MessagesSession = components["schemas"]["MessagesReponse"];

export type SessionCreee = components["schemas"]["SessionReponse"];
export type SessionResume = components["schemas"]["SessionResume"];
export type PageSessions = components["schemas"]["SessionsReponse"];
/** Corps d'envoi d'une question ; `pii_confirmee` (story 5.4, faux par défaut) : « Envoyer quand même » après l'avertissement. */
export type QuestionEntree = Omit<components["schemas"]["QuestionEntree"], "pii_confirmee"> & { pii_confirmee?: boolean };
export type HistoriqueSupprime = components["schemas"]["HistoriqueSupprimeReponse"];

/** `POST /api/v1/sessions` (sans corps) : crée une Session vide. */
export function creerSession(): Promise<SessionCreee> {
  return appelerApi<SessionCreee>("/api/v1/sessions", { method: "POST" });
}

/**
 * `POST /api/v1/sessions/{id}/messages` : enregistre la question et ouvre le flux de la Réponse
 * (`text/event-stream`, à lire avec `lireEvenements`). Une erreur JSON avant le flux est levée en `ErreurApi`.
 */
export function envoyerQuestion(
  sessionId: string,
  corps: QuestionEntree,
  signal?: AbortSignal,
  /** Rejeu d'une question affichée : un `401` ne redirige pas, l'appelant affiche « Se reconnecter » (story 3.13). */
  options: { sansEcran?: boolean } = {},
): Promise<ReadableStream<Uint8Array>> {
  return appelerFlux(`/api/v1/sessions/${encodeURIComponent(sessionId)}/messages`, { body: corps, signal }, options);
}

export interface OptionsMessages {
  signal?: AbortSignal;
  /** Curseur opaque (`next_cursor` de la page précédente) : demande la page des messages plus anciens (story 4.2). */
  avant?: string | null;
}

/**
 * Une page de la conversation de la Session de l'appelant (chronologique, sans réponse en cours de génération) : sans
 * `avant`, la dernière page ; avec `avant`, la page plus ancienne. `next_cursor` est nul (ou absent) à la première page.
 */
export function listerMessages(sessionId: string, { signal, avant }: OptionsMessages = {}): Promise<MessagesSession> {
  const requete = avant ? `?avant=${encodeURIComponent(avant)}` : "";
  return appelerApi<MessagesSession>(`/api/v1/sessions/${encodeURIComponent(sessionId)}/messages${requete}`, { signal });
}

export type Evaluation = NonNullable<components["schemas"]["EvaluationEntree"]["evaluation"]>;
export type EvaluationEnregistree = components["schemas"]["EvaluationReponse"];

/**
 * `POST /api/v1/sessions/{id}/messages/{message_id}/regenerate` (sans corps) : même flux SSE que l'envoi, sans
 * nouvelle question (story 3.12). Une erreur JSON avant le flux (404, 409 `REGENERATION_IMPOSSIBLE`, 503) est levée en `ErreurApi`.
 */
export function regenererReponse(
  sessionId: string,
  messageId: string,
  signal?: AbortSignal,
): Promise<ReadableStream<Uint8Array>> {
  return appelerFlux(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}/regenerate`,
    { body: undefined, signal },
  );
}

/** `PUT …/evaluation` : enregistre l'évaluation de la Réponse (`null` la retire). Idempotent ; l'échec est remonté tel quel (retour en arrière côté écran). */
export function evaluerMessage(
  sessionId: string,
  messageId: string,
  evaluation: Evaluation | null,
): Promise<EvaluationEnregistree> {
  return appelerApi<EvaluationEnregistree>(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/messages/${encodeURIComponent(messageId)}/evaluation`,
    { method: "PUT", body: { evaluation }, silencieux: true, sansRejeu: true },
  );
}

/**
 * `GET /api/v1/sessions` (story 4.1) : une page des sessions de l'Étudiant, `curseur` opaque venant de `next_cursor`.
 * `q` (story 4.6) : recherche par titre et par contenu ; jamais journalisé ni placé ailleurs que dans la requête.
 */
export function listerSessions(
  curseur?: string | null,
  { signal, q }: { signal?: AbortSignal; q?: string } = {},
): Promise<PageSessions> {
  const params = new URLSearchParams();
  if (curseur) params.set("curseur", curseur);
  if (q) params.set("q", q);
  const requete = params.size > 0 ? `?${params.toString()}` : "";
  return appelerApi<PageSessions>(`/api/v1/sessions${requete}`, { signal });
}

/**
 * `PATCH /api/v1/sessions/{id}` (story 4.5) : renomme la session. Sans rejeu automatique (la file des renommages est
 * gérée par `renommage.ts`) ; l'échec est remonté tel quel (`SESSION_INTROUVABLE`, `REQUETE_INVALIDE`, réseau, 5xx).
 */
export function renommerSessionApi(sessionId: string, titre: string): Promise<SessionResume> {
  return appelerApi<SessionResume>(`/api/v1/sessions/${encodeURIComponent(sessionId)}`, {
    method: "PATCH",
    body: { titre },
    silencieux: true,
    sansRejeu: true,
  });
}

/**
 * `DELETE /api/v1/sessions/{id}` (story 4.7) : supprime la session avec ses messages, ses sources et son résumé (`204`).
 * Sans rejeu automatique (non idempotente : un second appel donne `404 SESSION_INTROUVABLE`) ; l'échec est remonté tel quel.
 */
export function supprimerSessionApi(sessionId: string): Promise<void> {
  return appelerApi<void>(`/api/v1/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
    silencieux: true,
    sansRejeu: true,
  });
}

/** `DELETE /api/v1/me/sessions` (story 4.8, sans corps ni paramètre) : supprime toutes les sessions de l'Étudiant. */
export function supprimerHistoriqueApi(): Promise<HistoriqueSupprime> {
  return appelerApi<HistoriqueSupprime>("/api/v1/me/sessions", { method: "DELETE", silencieux: true, sansRejeu: true });
}
