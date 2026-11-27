"use client";

import { useContext } from "react";
import { ContextePanneau, ContexteSourcesReponse } from "@/components/sources/contexte-sources";
import { estDocumentSupprime, nomAccessibleSource } from "@/lib/sources/presentation";
import { cn } from "@/lib/utils";

/** Numéros d'une citation depuis l'attribut `data-citation` (« 1,3 ») ; les valeurs invalides sont ignorées. */
export function numerosDeCitation(brut: string): number[] {
  return brut
    .split(",")
    .map((n) => Number(n))
    .filter((n) => Number.isInteger(n) && n >= 1);
}

// Citation [n] (`citation` de DESIGN.md) : pastille de 20 px (`full`, fond `accent-soft`, texte `accent-ink`,
// numéro 12 px en 600), cible tactile de 44 px de haut par pseudo-élément invisible. Horizontalement, la zone
// déborde de 4 px de chaque côté, soit la moitié des 8 px de marge minimale entre deux citations : deux zones
// ne se chevauchent jamais. Des citations adjacentes (« [1][2] ») forment UN bouton qui ouvre la première. La
// pastille de la source affichée dans le panneau passe en accent (`bg-accent`). Nom : « Source 1 : titre, page 12 » ou, pour une
// Source web (story 3.11, même composant), « Source 6 : titre, domaine ».
export function Citation({ numeros }: { numeros: readonly number[] }) {
  const reponse = useContext(ContexteSourcesReponse);
  const panneau = useContext(ContextePanneau);
  const premiere = reponse?.sources.find((s) => s.ordre === numeros[0]);
  if (!reponse || !premiere) return null;
  // Citation groupée (« [2][3] ») : le bouton ouvre la première Source NON supprimée du groupe si elle existe ; sinon (toutes
  // supprimées) la note de la première. Le nom accessible est celui de la Source réellement ouverte.
  const cible =
    numeros
      .map((n) => reponse.sources.find((s) => s.ordre === n))
      .find((s) => s !== undefined && !estDocumentSupprime(s)) ?? premiere;
  // Active : identifiée par l'identifiant STABLE de la Source (le même en direct et en historique), jamais par
  // une clé de Réponse qui peut changer quand la réponse en direct devient une réponse d'historique.
  const idActif = panneau?.actif?.sourceId ?? null;
  const estActif = (n: number) => idActif !== null && reponse.sources.find((s) => s.ordre === n)?.id === idActif;
  return (
    <button
      type="button"
      aria-label={nomAccessibleSource(cible)}
      // Source « document supprimé » (story 3.14) : la citation reste visible et nommée ; un appui ouvre la courte note.
      aria-haspopup={estDocumentSupprime(cible) ? undefined : "dialog"}
      data-citation=""
      onClick={(e) => panneau?.ouvrir(reponse.cle, reponse.sources, cible.ordre, e.currentTarget)}
      className="relative mx-1 inline-flex items-center gap-0.5 rounded-full align-text-bottom outline-none before:absolute before:-inset-x-1 before:-inset-y-3 before:content-[''] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
    >
      {numeros.map((n) => (
        <span
          key={n}
          aria-hidden="true"
          data-actif={estActif(n) ? "" : undefined}
          className={cn(
            "inline-flex size-5 items-center justify-center rounded-full text-[12px] leading-none font-semibold tabular-nums",
            estActif(n) ? "bg-accent text-on-accent" : "bg-accent-soft text-accent-ink",
          )}
        >
          {n}
        </span>
      ))}
    </button>
  );
}
