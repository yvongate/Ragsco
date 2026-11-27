import type { Metadata } from "next";
import { VueSession } from "@/components/chat/vue-session";
import { TEXTES_SESSION } from "@/lib/messages";

export const metadata: Metadata = { title: TEXTES_SESSION.titre };

// L'envoi d'une question depuis la Session est branché par défaut dans `VueSession` (story 3.5).
export default async function PageSession({ params }: { params: Promise<{ session_id: string }> }) {
  const { session_id: sessionId } = await params;
  // `key` : une autre Session remonte l'écran (aucun état de la précédente ne survit).
  return <VueSession key={sessionId} sessionId={sessionId} />;
}
