import { createBrowserClient } from "@supabase/ssr";
import type { SupabaseClient } from "@supabase/supabase-js";

// Client Supabase navigateur unique (flux PKCE). Les variables NEXT_PUBLIC_* sont lues par
// leur nom littéral pour que Next.js les intègre au code client.

let client: SupabaseClient | null = null;

export function clientSupabase(): SupabaseClient {
  if (client) return client;
  const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const cle = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;
  if (!url || !cle) {
    throw new Error(
      "Configuration manquante : définissez NEXT_PUBLIC_SUPABASE_URL et NEXT_PUBLIC_SUPABASE_ANON_KEY.",
    );
  }
  // detectSessionInUrl désactivé : l'échange du code est fait une seule fois, explicitement,
  // par la logique du callback (évite un double échange en développement).
  client = createBrowserClient(url, cle, { auth: { flowType: "pkce", detectSessionInUrl: false } });
  return client;
}

/** Jeton d'accès courant (renouvelé par Supabase s'il approche de l'échéance), ou null. */
export async function jetonCourant(): Promise<string | null> {
  const { data } = await clientSupabase().auth.getSession();
  return data.session?.access_token ?? null;
}
