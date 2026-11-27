"use client";

import { useId, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { TEXTES_GRAPHIQUES } from "@/lib/messages";

// Bloc d'un graphique : titre (h2), période, phrase d'explication, bouton « Afficher en tableau » qui remplace le graphique par son
// alternative accessible (annoncé une fois par `annoncer`, région `aria-live="polite"` de la page). `message` remplace le graphique
// et le bouton (données insuffisantes, classement vide) ; `pied` s'affiche toujours sous le graphique.
export function BlocGraphique({
  titre,
  periode,
  explication,
  graphique,
  tableau,
  message,
  entete,
  pied,
  annoncer,
}: {
  titre: string;
  periode?: string;
  explication: string;
  graphique: ReactNode;
  tableau: ReactNode;
  message?: string;
  entete?: ReactNode;
  pied?: ReactNode;
  annoncer: (texte: string) => void;
}) {
  const [enTableau, setEnTableau] = useState(false);
  const idTitre = useId();
  const basculer = () => {
    annoncer(enTableau ? TEXTES_GRAPHIQUES.graphiqueAffiche : TEXTES_GRAPHIQUES.tableauAffiche);
    setEnTableau(!enTableau);
  };
  return (
    <section aria-labelledby={idTitre} className="flex flex-col gap-3 rounded-lg border border-border bg-surface-raised p-4">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
        <div className="flex min-w-0 flex-col gap-1">
          <h2 id={idTitre} className="title text-ink">
            {titre}
          </h2>
          {periode && <p className="meta text-ink-muted">{periode}</p>}
          <p className="meta text-ink-muted">{explication}</p>
        </div>
        {!message && (
          <Button variant="secondary" onClick={basculer}>
            {enTableau ? TEXTES_GRAPHIQUES.afficherGraphique : TEXTES_GRAPHIQUES.afficherTableau}
          </Button>
        )}
      </div>
      {entete}
      {message ? <p className="body text-ink">{message}</p> : enTableau ? tableau : graphique}
      {pied}
    </section>
  );
}
