"use client";

import { useCallback, useEffect, useState } from "react";
import { lireGardeFous, type GardeFous, type Periode } from "@/lib/admin/api";

interface Resultat {
  cle: string;
  periode: Periode;
  etat: "ok" | "erreur";
  donnees: GardeFous | null;
}

// Déclenchements de garde-fous de la période de la page (story 6.7). Même comportement que `useStatistiques` : au changement de
// période, le bloc déjà affiché est conservé (`occupe`, rendu en `aria-busy`) jusqu'à la nouvelle réponse ; la réponse d'une
// requête périmée est ignorée. Une erreur est propre à ce bloc : les autres blocs de la page restent affichés.
export function useGardeFous(periode: Periode) {
  const [essai, setEssai] = useState(0);
  const [resultat, setResultat] = useState<Resultat | null>(null);
  const cle = `${periode}|${essai}`;

  useEffect(() => {
    const controleur = new AbortController();
    lireGardeFous(periode, controleur.signal).then(
      (donnees) => {
        if (!controleur.signal.aborted) setResultat({ cle, periode, etat: "ok", donnees });
      },
      () => {
        if (!controleur.signal.aborted) setResultat({ cle, periode, etat: "erreur", donnees: null });
      },
    );
    return () => controleur.abort();
  }, [cle, periode]);

  const courant = resultat?.cle === cle ? resultat : null;
  const occupe = courant === null && resultat?.etat === "ok";
  const affiche = courant ?? (occupe ? resultat : null);
  const reessayer = useCallback(() => setEssai((n) => n + 1), []);
  return {
    etat: affiche?.etat ?? ("chargement" as const),
    donnees: affiche?.donnees ?? null,
    periodeAffichee: affiche?.periode ?? periode,
    occupe,
    reessayer,
  };
}
