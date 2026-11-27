"use client";

import { useCallback, useEffect, useState } from "react";

// Pile des couches ouvertes (menu, dialogue, feuille, panneau d'extrait, tiroir) : UX-DR66. Échap ferme UNIQUEMENT
// la couche au sommet de la pile (la plus récemment ouverte) ; il n'arrête une génération que si AUCUNE couche n'est
// ouverte. Chaque couche s'inscrit à l'ouverture (`useCouche`) et ne traite Échap que si `estSommet()` est vrai ;
// elle ignore aussi un événement déjà traité (`defaultPrevented`) ou une composition IME.

let pile: symbol[] = [];

/** Au moins une couche est ouverte. */
export function coucheOuverte(): boolean {
  return pile.length > 0;
}

/** Échap est un événement à ignorer : déjà traité par une couche, composition IME (`isComposing`, `keyCode` 229). */
export function echapIgnore(e: KeyboardEvent): boolean {
  return e.defaultPrevented || e.isComposing || e.keyCode === 229;
}

/**
 * Inscrit la couche dans la pile tant que `actif` est vrai ; renvoie `estSommet` (stable) : la couche est-elle la plus
 * récente ? Un Échap ne ferme que la couche au sommet.
 */
export function useCouche(actif: boolean): () => boolean {
  const [id] = useState(() => Symbol("couche"));
  useEffect(() => {
    if (!actif) return;
    pile = [...pile, id];
    return () => {
      pile = pile.filter((c) => c !== id);
    };
  }, [actif, id]);
  return useCallback(() => pile[pile.length - 1] === id, [id]);
}

/** Pour les tests : remet la pile à zéro. */
export function reinitialiserCouches(): void {
  pile = [];
}
