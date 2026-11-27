"use client";

import { useEffect, useRef, useState, type RefObject } from "react";

export const LARGEUR_PAR_DEFAUT = 560;

/** Largeur (px) du conteneur d'un graphique SVG, suivie au redimensionnement ; valeur par défaut hors navigateur (tests). */
export function useLargeur<T extends HTMLElement>(): [RefObject<T | null>, number] {
  const ref = useRef<T | null>(null);
  const [largeur, setLargeur] = useState(LARGEUR_PAR_DEFAUT);
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const lire = () => {
      const l = Math.floor(element.clientWidth);
      if (l > 0) setLargeur(l);
    };
    lire();
    if (typeof ResizeObserver === "undefined") return;
    const observateur = new ResizeObserver(lire);
    observateur.observe(element);
    return () => observateur.disconnect();
  }, []);
  return [ref, largeur];
}
