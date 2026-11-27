"use client";

import { useEffect, useState } from "react";
import { useEtatEnvoi } from "@/components/chat/use-envoi";

/** Décompte de la limite par minute (story 5.3) : secondes restantes tant que l'envoi est suspendu, nul sinon. */
export interface EtatLimite {
  restant: number | null;
  /** Le décompte vient de se terminer : annonce unique « Vous pouvez de nouveau envoyer une question. ». */
  reactivation: boolean;
}

/**
 * Décompte dérivé du `429 RATE_LIMITED` du store d'envoi (fin = reprise locale). Mise à jour chaque seconde, sans animation ;
 * à zéro, l'envoi se réactive de lui-même. Un second `429` (nouvel objet `limite`) relance le décompte, sans second bandeau.
 */
export function useLimiteEnvoi(): EtatLimite {
  const { limite } = useEtatEnvoi();
  const [maintenant, setMaintenant] = useState(() => Date.now());
  const [fini, setFini] = useState<number | null>(null);

  useEffect(() => {
    if (limite === null) return;
    const cle = limite.cle;
    const finA = limite.finA;
    // Une minuterie après l'autre (jamais d'intervalle) : un tic par seconde, le dernier fixe la fin du décompte.
    let minuteur: ReturnType<typeof setTimeout>;
    const planifier = () => {
      minuteur = setTimeout(() => {
        const t = Date.now();
        setMaintenant(t);
        if (t >= finA) setFini(cle);
        else planifier();
      }, 1000);
    };
    planifier();
    // Premier recalage dès le prochain tour : l'horloge locale du composant peut dater de son montage.
    const recalage = setTimeout(() => setMaintenant(Date.now()), 0);
    return () => {
      clearTimeout(minuteur);
      clearTimeout(recalage);
    };
  }, [limite]);

  const restant =
    limite !== null && maintenant < limite.finA
      ? Math.min(limite.secondes, Math.max(1, Math.ceil((limite.finA - maintenant) / 1000)))
      : null;
  return { restant, reactivation: limite !== null && fini === limite.cle && restant === null };
}
