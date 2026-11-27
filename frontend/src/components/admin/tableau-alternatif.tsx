import { cn } from "@/lib/utils";

export interface LigneAlternative {
  cle: string;
  libelle: string;
  valeur: number;
}

// Alternative accessible d'un graphique : tableau à deux colonnes (en-têtes `label`, lignes séparées par `border`, sans zébrage).
// À 820 px et moins chaque ligne devient une liste à deux niveaux (libellé, puis « Colonne : valeur »), sans défilement horizontal.
const GRILLE = "grid grid-cols-1 items-baseline gap-x-3 min-[821px]:grid-cols-[minmax(0,1fr)_6rem]";

export function TableauAlternatif({
  nom,
  colonneLibelle,
  colonneValeur,
  lignes,
}: {
  nom: string;
  colonneLibelle: string;
  colonneValeur: string;
  lignes: LigneAlternative[];
}) {
  const nombre = new Intl.NumberFormat("fr-FR");
  return (
    <div role="table" aria-label={nom} tabIndex={0} className="w-full rounded-md outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring">
      <div role="rowgroup">
        <div role="row" className={cn(GRILLE, "hidden border-b border-border pb-2 min-[821px]:grid")}>
          <div role="columnheader" className="label text-ink">
            {colonneLibelle}
          </div>
          <div role="columnheader" className="label text-right text-ink">
            {colonneValeur}
          </div>
        </div>
      </div>
      <div role="rowgroup">
        {lignes.map((l) => (
          <div key={l.cle} role="row" data-testid="ligne-alternative" className={cn(GRILLE, "gap-y-0.5 border-b border-border py-2 min-[821px]:min-h-10 min-[821px]:py-1")}>
            <div role="cell" title={l.libelle} className="body min-w-0 break-words text-ink">
              {l.libelle}
            </div>
            <div role="cell" className="meta tabular-nums text-ink-muted min-[821px]:body min-[821px]:text-right min-[821px]:text-ink">
              <span className="min-[821px]:hidden">{colonneValeur} : </span>
              {nombre.format(l.valeur)}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
