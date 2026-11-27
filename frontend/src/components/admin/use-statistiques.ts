"use client";

import { useCallback, useEffect, useState } from "react";
import { lireStatistiques, type Periode, type Statistiques } from "@/lib/admin/api";

interface Resultat {
  cle: string;
  periode: Periode;
  etat: "ok" | "erreur";
  donnees: Statistiques | null;
}

// Statistiques d'une période (30 jours par défaut). Au changement de période, les blocs déjà affichés sont conservés (`occupe`,
// rendu en `aria-busy`) jusqu'à la nouvelle réponse ; la réponse d'une requête périmée est ignorée. `periodeAffichee` est celle
// des données montrées (jamais celle du bouton choisi tant que la réponse n'est pas arrivée).
export function useStatistiques() {
  const [periode, setPeriode] = useState<Periode>(30);
  const [essai, setEssai] = useState(0);
  const [resultat, setResultat] = useState<Resultat | null>(null);
  const cle = `${periode}|${essai}`;

  useEffect(() => {
    const controleur = new AbortController();
    lireStatistiques(periode, controleur.signal).then(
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
    periode,
    setPeriode,
    etat: affiche?.etat ?? ("chargement" as const),
    donnees: affiche?.donnees ?? null,
    periodeAffichee: affiche?.periode ?? periode,
    occupe,
    reessayer,
  };
}
