"use client";

import { useSyncExternalStore } from "react";

function abonner(rappel: () => void): () => void {
  window.addEventListener("online", rappel);
  window.addEventListener("offline", rappel);
  return () => {
    window.removeEventListener("online", rappel);
    window.removeEventListener("offline", rappel);
  };
}

// Sans `navigator.onLine` (environnement inconnu), le navigateur est supposé en ligne.
const lire = (): boolean => (typeof navigator === "undefined" ? true : navigator.onLine !== false);

/** Le navigateur est-il en ligne ? (événements `online` et `offline`, valeur initiale `navigator.onLine`, story 3.13). */
export function useEnLigne(): boolean {
  return useSyncExternalStore(abonner, lire, () => true);
}
