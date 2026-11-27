"use client";

import { useId, useState } from "react";
import { ChevronRight } from "lucide-react";
import { useMouvementReduit } from "@/components/chat/reponse";
import { TEXTES_ETAPES } from "@/lib/messages";
import type { EtapeRecue } from "@/lib/sessions/envoi";
import { lignesEtapes } from "@/lib/sessions/etapes";
import { cn } from "@/lib/utils";

// Étapes de la recherche (story 3.7) : composant propre, ni `reasoning` ni `plan`. Avant le premier jeton :
// une ligne `meta` par étape (icône Lucide), la dernière, active, pulsant lentement (jamais sous
// `prefers-reduced-motion`). Dès le premier jeton (ou la fin sans texte) : une seule ligne dépliable
// (`aria-expanded`). Jamais annoncées aux lecteurs d'écran ligne par ligne (`aria-live="off"`, la région
// « recherche en cours » existe déjà) ; absentes d'un message rechargé (aucun événement `etape` conservé).
export function EtapesRecherche({ etapes, enAttente }: { etapes: readonly EtapeRecue[]; enAttente: boolean }) {
  const lignes = lignesEtapes(etapes);
  const reduit = useMouvementReduit();
  const [ouvert, setOuvert] = useState(false);
  const idListe = useId();
  if (lignes.length === 0) return null;

  const liste = (
    <ul id={idListe} aria-label={TEXTES_ETAPES.liste} className="flex flex-col gap-1">
      {lignes.map((l, i) => {
        const Icone = l.icone;
        const active = enAttente && i === lignes.length - 1;
        return (
          <li
            key={l.cle}
            data-actif={active ? "" : undefined}
            className={cn("meta flex items-center gap-2 text-ink-muted", active && !reduit && "pulse-lent")}
          >
            <Icone aria-hidden="true" className="size-4 shrink-0 [stroke-width:1.75]" />
            {l.texte}
          </li>
        );
      })}
    </ul>
  );

  return (
    <div data-testid="etapes-recherche" aria-live="off" className="min-w-0 pl-9">
      {enAttente ? (
        liste
      ) : (
        <>
          <button
            type="button"
            aria-expanded={ouvert}
            aria-controls={ouvert ? idListe : undefined}
            onClick={() => setOuvert((o) => !o)}
            className="meta inline-flex min-h-touch items-center gap-2 text-ink-muted outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
          >
            <ChevronRight
              aria-hidden="true"
              className={cn("size-4 shrink-0 [stroke-width:1.75]", ouvert && "rotate-90")}
            />
            {TEXTES_ETAPES.voirLesEtapes}
          </button>
          {ouvert && liste}
        </>
      )}
    </div>
  );
}
