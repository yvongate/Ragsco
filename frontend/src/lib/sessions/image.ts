// Image de la page citée (story 3.10) : `GET /api/v1/sessions/{session_id}/sources/{source_id}/image`, lue par
// `fetch` avec le jeton Bearer (401 géré comme ailleurs). Le numéro de page n'est jamais envoyé : le serveur le lit
// dans la Source. Le résultat est un `Blob` : l'appelant en fait une URL d'objet locale et la révoque.

import { appelerImage } from "@/lib/auth/session";

export function lireImagePage(sessionId: string, sourceId: string, signal?: AbortSignal): Promise<Blob> {
  return appelerImage(
    `/api/v1/sessions/${encodeURIComponent(sessionId)}/sources/${encodeURIComponent(sourceId)}/image`,
    { signal },
  );
}
