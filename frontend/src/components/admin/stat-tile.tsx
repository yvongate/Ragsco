import type { ReactNode } from "react";

// Tuile de chiffre : fond `surface`, libellé en `meta`, chiffre en `title` (chiffres tabulaires). Groupe nommé pour les lecteurs
// d'écran (« Documents : 38 au total… ») : le nom porte le résumé complet, jamais une couleur seule.
export function StatTile({
  libelle,
  valeur,
  nom,
  children,
  pied,
  decritPar,
}: {
  libelle: string;
  valeur: number;
  nom: string;
  children?: ReactNode;
  pied?: ReactNode;
  /** Identifiant d'un élément qui décrit la tuile (ex. marqueur d'avertissement), lu avec son nom. */
  decritPar?: string;
}) {
  return (
    <div role="group" aria-label={nom} aria-describedby={decritPar} className="flex min-w-0 flex-col gap-1 rounded-lg bg-surface p-4">
      <p aria-hidden="true" className="meta text-ink-muted">
        {libelle}
      </p>
      <p aria-hidden="true" data-testid="valeur-tuile" className="title tabular-nums text-ink">
        {new Intl.NumberFormat("fr-FR").format(valeur)}
      </p>
      {children && (
        <ul aria-hidden="true" className="meta tabular-nums flex flex-col gap-0.5 text-ink-muted">
          {children}
        </ul>
      )}
      {pied}
    </div>
  );
}
