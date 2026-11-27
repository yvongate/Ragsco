"use client";

import { useLayoutEffect, useRef } from "react";
import type { DocumentListe } from "@/lib/documents/api";
import { TEXTES_DOCUMENTS } from "@/lib/messages";

// Barre fine d'avancement de l'indexation (`role="progressbar"`, 4 px) et texte « 12 / 40 pages ».
// La largeur est posée par JavaScript (jamais d'attribut `style` dans le HTML rendu côté serveur,
// la CSP interdisant `unsafe-inline`). Sans total de pages : état indéterminé, aucune valeur inventée.
export function ProgressionIndexation({
  nom,
  progression,
}: {
  nom: string;
  progression: DocumentListe["progression"];
}) {
  const remplissage = useRef<HTMLDivElement>(null);
  const total = progression?.pages_total ?? null;
  const determinee =
    progression !== null && total !== null && Number.isFinite(total) && total > 0 && Number.isFinite(progression.pages_traitees);
  const traitees = determinee ? Math.max(0, Math.min(progression.pages_traitees, total)) : 0;
  const pourcentage = determinee ? Math.round((traitees / total) * 100) : 0;

  // Aussi au passage de l'état indéterminé à l'état déterminé (le pourcentage peut rester identique).
  useLayoutEffect(() => {
    if (remplissage.current) remplissage.current.style.width = `${pourcentage}%`;
  }, [pourcentage, determinee]);

  if (!determinee) {
    return (
      <div
        role="progressbar"
        aria-label={TEXTES_DOCUMENTS.progressionIndeterminee(nom)}
        className="h-1 w-24 overflow-hidden rounded-full bg-border"
      >
        <div className="pulse-lent h-full w-1/3 rounded-full bg-accent-vis" />
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-1">
      <div
        role="progressbar"
        aria-label={TEXTES_DOCUMENTS.progressionLibelle(nom, traitees, total)}
        aria-valuemin={0}
        aria-valuemax={total}
        aria-valuenow={traitees}
        className="h-1 w-24 overflow-hidden rounded-full bg-border"
      >
        <div ref={remplissage} className="h-full rounded-full bg-accent-vis" />
      </div>
      <span className="meta tabular-nums text-ink-muted">{TEXTES_DOCUMENTS.progressionPages(traitees, total)}</span>
    </div>
  );
}
