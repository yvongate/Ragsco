"use client";

import { useEffect, useRef, type RefObject } from "react";
import { echapIgnore, useCouche } from "@/lib/couches";

const FOCALISABLES =
  'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';

export function elementsFocalisables(conteneur: HTMLElement): HTMLElement[] {
  return Array.from(conteneur.querySelectorAll<HTMLElement>(FOCALISABLES));
}

/**
 * Couche modale (tiroir) : focus placé dans le conteneur à l'ouverture, piégé tant qu'elle est
 * ouverte (Tab et Maj+Tab bouclent), Échap la ferme, et le focus est rendu au déclencheur
 * (sauf si `sauterRetour` est vrai : le déclencheur est alors masqué, l'appelant place le focus).
 */
export function usePiegeFocus(
  actif: boolean,
  conteneur: RefObject<HTMLElement | null>,
  declencheur: RefObject<HTMLElement | null>,
  surEchap: () => void,
  sauterRetour?: RefObject<boolean>,
): void {
  const estSommet = useCouche(actif); // tiroir ou dialogue ouvert : Échap n'arrête pas une génération (UX-DR66)
  const echap = useRef(surEchap);
  useEffect(() => {
    echap.current = surEchap;
  });

  useEffect(() => {
    if (!actif) return;
    const zone = conteneur.current;
    const retour = declencheur.current;
    if (zone) (elementsFocalisables(zone)[0] ?? zone).focus();

    const surTouche = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        // Seule la couche la plus récente se ferme ; un événement déjà traité ou une composition IME est ignoré.
        if (echapIgnore(e) || !estSommet()) return;
        e.preventDefault();
        echap.current();
        return;
      }
      if (e.key !== "Tab" || !zone) return;
      const liste = elementsFocalisables(zone);
      if (liste.length === 0) {
        e.preventDefault();
        return;
      }
      const premier = liste[0];
      const dernier = liste[liste.length - 1];
      const actuel = document.activeElement;
      if (!zone.contains(actuel)) {
        e.preventDefault();
        premier.focus();
      } else if (e.shiftKey && actuel === premier) {
        e.preventDefault();
        dernier.focus();
      } else if (!e.shiftKey && actuel === dernier) {
        e.preventDefault();
        premier.focus();
      }
    };
    document.addEventListener("keydown", surTouche);
    return () => {
      document.removeEventListener("keydown", surTouche);
      if (sauterRetour?.current) sauterRetour.current = false;
      else retour?.focus();
    };
  }, [actif, conteneur, declencheur, sauterRetour, estSommet]);
}
