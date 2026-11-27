"use client";

import { useSyncExternalStore } from "react";

// Hauteur (px) masquée en bas de l'écran par le clavier virtuel, d'après `visualViewport`.
// 0 sans clavier, sans `visualViewport` (ordinateur, anciens navigateurs) et pendant le rendu serveur.
function abonner(rappel: () => void): () => void {
  const vv = typeof window !== "undefined" ? window.visualViewport : null;
  if (!vv) return () => {};
  vv.addEventListener("resize", rappel);
  vv.addEventListener("scroll", rappel);
  return () => {
    vv.removeEventListener("resize", rappel);
    vv.removeEventListener("scroll", rappel);
  };
}

function lire(): number {
  const vv = typeof window !== "undefined" ? window.visualViewport : null;
  if (!vv) return 0;
  // Pincement-zoom : la hauteur visuelle rétrécit sans clavier, on ne décale rien.
  if (Math.abs((vv.scale ?? 1) - 1) > 0.01) return 0;
  return Math.max(0, Math.round(window.innerHeight - vv.height - vv.offsetTop));
}

export function useDecalageClavier(): number {
  return useSyncExternalStore(abonner, lire, () => 0);
}
