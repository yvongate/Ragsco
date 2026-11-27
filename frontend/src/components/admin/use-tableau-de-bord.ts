"use client";

import { useCallback, useEffect, useState } from "react";
import { lireTableauDeBord, type TableauDeBord } from "@/lib/admin/api";

interface Resultat {
  essai: number;
  etat: "ok" | "erreur";
  donnees: TableauDeBord | null;
}

// Chiffres chargés à chaque ouverture de la page (et à « Réessayer ») : aucune mise à jour automatique en continu. La réponse d'une
// requête abandonnée (page quittée, nouvel essai) est ignorée ; jamais de tuiles à zéro en cas d'erreur.
export function useTableauDeBord() {
  const [essai, setEssai] = useState(0);
  const [resultat, setResultat] = useState<Resultat | null>(null);

  useEffect(() => {
    const controleur = new AbortController();
    lireTableauDeBord(controleur.signal).then(
      (donnees) => {
        if (!controleur.signal.aborted) setResultat({ essai, etat: "ok", donnees });
      },
      () => {
        if (!controleur.signal.aborted) setResultat({ essai, etat: "erreur", donnees: null });
      },
    );
    return () => controleur.abort();
  }, [essai]);

  const courant = resultat?.essai === essai ? resultat : null;
  const reessayer = useCallback(() => setEssai((n) => n + 1), []);
  return { etat: courant?.etat ?? ("chargement" as const), donnees: courant?.donnees ?? null, reessayer };
}
