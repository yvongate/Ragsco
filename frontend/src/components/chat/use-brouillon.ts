"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { enregistrerBrouillon, lireBrouillon, supprimerBrouillon } from "@/lib/brouillons";

const AUCUNE = Symbol("aucune");

/**
 * Brouillon de la saisie, conservé par Session (`idSession` nul ou absent : l'Accueil, clé propre).
 * Lu après le montage (jamais pendant le rendu serveur) et appliqué seulement si l'Étudiant n'a
 * rien tapé entre-temps ; un changement de Session repart d'un champ propre (jamais de fuite d'une
 * Session à l'autre). Chaque accès au stockage est protégé par `lib/brouillons`.
 */
export function useBrouillon(idSession?: string | null) {
  const [texte, setTexteBrut] = useState("");
  const touche = useRef(false);
  const derniere = useRef<string | null | typeof AUCUNE>(AUCUNE);
  const cle = idSession ?? null;

  useEffect(() => {
    if (derniere.current !== AUCUNE && derniere.current !== cle) touche.current = false;
    derniere.current = cle;
    if (touche.current) return; // l'Étudiant a déjà tapé : on ne l'écrase pas
    setTexteBrut(lireBrouillon(cle) ?? "");
  }, [cle]);

  const changer = useCallback(
    (valeur: string) => {
      touche.current = true;
      setTexteBrut(valeur);
      enregistrerBrouillon(cle, valeur);
    },
    [cle],
  );

  const vider = useCallback(() => {
    touche.current = true;
    setTexteBrut("");
    supprimerBrouillon(cle);
  }, [cle]);

  return { texte, changer, vider };
}
