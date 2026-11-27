"use client";

import { useCallback, useState } from "react";

/** Région `aria-live="polite"` visuellement masquée : chaque annonce est lue une fois (la clé change à chaque message). */
export function useAnnonces() {
  const [annonce, setAnnonce] = useState({ id: 0, texte: "" });
  const annoncer = useCallback((texte: string) => setAnnonce((a) => ({ id: a.id + 1, texte })), []);
  const region = (
    <p role="status" aria-live="polite" className="sr-only">
      <span key={annonce.id}>{annonce.texte}</span>
    </p>
  );
  return { annoncer, region };
}
