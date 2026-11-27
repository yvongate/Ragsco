"use client";

import { useId } from "react";
import { Check } from "lucide-react";
import type { Periode } from "@/lib/admin/api";
import { TEXTES_PERIODE } from "@/lib/messages";
import { cn } from "@/lib/utils";

const OPTIONS: { valeur: Periode; libelle: string }[] = [
  { valeur: 7, libelle: TEXTES_PERIODE.sept },
  { valeur: 30, libelle: TEXTES_PERIODE.trente },
];

// Groupe de deux boutons radio (7 jours, 30 jours ; 44 px de haut). L'état actif n'est pas porté par la couleur seule : coche,
// graisse et contour renforcé. Navigation au clavier native des boutons radio (flèches).
export function SelecteurPeriode({ valeur, surChangement }: { valeur: Periode; surChangement: (p: Periode) => void }) {
  const nom = useId();
  return (
    <div role="radiogroup" aria-label={TEXTES_PERIODE.groupe} className="inline-flex gap-2">
      {OPTIONS.map((o) => {
        const actif = o.valeur === valeur;
        return (
          <label
            key={o.valeur}
            className={cn(
              "label relative inline-flex min-h-touch cursor-pointer items-center justify-center gap-1.5 rounded-md border px-4 text-ink has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-focus-ring",
              actif ? "border-2 border-accent-vis bg-accent-soft font-semibold" : "border-border-strong bg-surface-raised hover:bg-surface",
            )}
          >
            <input
              type="radio"
              name={nom}
              value={o.valeur}
              checked={actif}
              onChange={() => surChangement(o.valeur)}
              className="absolute inset-0 size-full cursor-pointer opacity-0"
            />
            {actif && <Check aria-hidden="true" className="size-4 shrink-0 [stroke-width:2]" />}
            {o.libelle}
          </label>
        );
      })}
    </div>
  );
}
