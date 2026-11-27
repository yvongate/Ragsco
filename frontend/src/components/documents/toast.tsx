"use client";

import { useEffect, useRef, useState } from "react";

const DUREE_MS = 4_000;

// Toast `role="status"` : bas centré, 4 s, pause au survol et au focus. La région vivante reste
// montée en permanence pour que l'annonce soit lue ; le message n'est jamais la seule information.
// `identifiant` change à chaque nouveau message (le minuteur repart). `surFin` est appelé quand le
// message disparaît : l'appelant peut alors présenter le suivant de sa file.
export function Toast({
  message,
  identifiant,
  surFin,
  masqueAuxLecteurs = false,
}: {
  message: string | null;
  identifiant: number;
  surFin?: () => void;
  /** Message déjà annoncé par une autre région vivante : le toast reste visuel (une seule lecture). */
  masqueAuxLecteurs?: boolean;
}) {
  const surFinRef = useRef(surFin);
  useEffect(() => {
    surFinRef.current = surFin;
  });
  const [masque, setMasque] = useState(-1);
  // La pause est rattachée au message : un nouvel `identifiant` la remet à faux.
  const [pauseDe, setPauseDe] = useState<{ id: number; valeur: boolean }>({ id: -1, valeur: false });
  const pause = pauseDe.id === identifiant && pauseDe.valeur;
  const setPause = (valeur: boolean) => setPauseDe({ id: identifiant, valeur });
  const visible = message !== null && masque !== identifiant;

  useEffect(() => {
    if (!visible || pause) return;
    const minuteur = setTimeout(() => {
      setMasque(identifiant);
      surFinRef.current?.();
    }, DUREE_MS);
    return () => clearTimeout(minuteur);
  }, [visible, pause, identifiant]);

  return (
    <div className="pointer-events-none fixed inset-x-0 bottom-4 z-50 flex justify-center px-4">
      <div role="status">
        {visible && (
          <p
            aria-hidden={masqueAuxLecteurs || undefined}
            tabIndex={-1}
            onMouseEnter={() => setPause(true)}
            onMouseLeave={() => setPause(false)}
            onFocus={() => setPause(true)}
            onBlur={() => setPause(false)}
            className="body pointer-events-auto rounded-md bg-ink px-4 py-3 text-bg shadow-elev-2"
          >
            {message}
          </p>
        )}
      </div>
    </div>
  );
}
