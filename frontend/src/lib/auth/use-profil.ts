import { useSyncExternalStore } from "react";
import { abonnerProfil, lireProfilEnCache, type Profil } from "./session";

/** Profil en cache, réactif : se met à jour quand `/me` répond ou que le profil change. */
export function useProfilEnCache(): Profil | null {
  return useSyncExternalStore(abonnerProfil, lireProfilEnCache, () => null);
}
