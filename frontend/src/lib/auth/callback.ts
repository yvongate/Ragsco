// Logique du retour GitHub (`/auth/callback`) : échange du code PKCE, puis POST /api/v1/me.
// Retourne un résultat ; la navigation est faite par le composant.

import { ErreurApi, requete } from "@/lib/api/client";
import { consommerRetour } from "./retour";
import { espacePourRole, memoriserProfil, purgerSessionLocale, type Profil } from "./session";
import { clientSupabase } from "./supabase";
import type { MessageConnexion } from "./message-connexion";

export type ResultatCallback =
  | { type: "connecte"; destination: string }
  | { type: "retour-connexion"; message: MessageConnexion }
  | { type: "desactive" };

export async function traiterRetourGithub(params: URLSearchParams): Promise<ResultatCallback> {
  const code = params.get("code");
  if (params.get("error") || params.get("error_description") || !code) {
    return { type: "retour-connexion", message: "echec" };
  }

  try {
    const { error } = await clientSupabase().auth.exchangeCodeForSession(code);
    if (error) return { type: "retour-connexion", message: "echec" };
  } catch {
    return { type: "retour-connexion", message: "echec" };
  }

  try {
    const profil = await requete<Profil>("/api/v1/me", { method: "POST" });
    memoriserProfil(profil);
    // Le retour mémorisé est toujours revalidé à la lecture.
    return { type: "connecte", destination: consommerRetour() ?? espacePourRole(profil.role) };
  } catch (e) {
    if (e instanceof ErreurApi) {
      if (e.code === "COMPTE_DESACTIVE") return { type: "desactive" };
      if (e.code === "EMAIL_ABSENT") {
        await purgerSessionLocale();
        return { type: "retour-connexion", message: "EMAIL_ABSENT" };
      }
      if (e.code === "RATE_LIMITED") {
        await purgerSessionLocale();
        return { type: "retour-connexion", message: "RATE_LIMITED" };
      }
    }
    await purgerSessionLocale();
    return { type: "retour-connexion", message: "echec" };
  }
}
