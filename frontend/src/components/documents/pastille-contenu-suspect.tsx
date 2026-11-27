import Link from "next/link";
import { TriangleAlert } from "lucide-react";
import { TEXTES_DOCUMENTS } from "@/lib/messages";
import { cn } from "@/lib/utils";

// Pastille d'avertissement « Contenu suspect détecté » : fond neutre, icône ET libellé toujours
// visibles ; la teinte `warning` ne colore que l'icône et le texte, jamais l'accent (UX-DR3).
// Avec `href`, la pastille est un lien vers la section « Passages en quarantaine » du détail.
export function PastilleContenuSuspect({ className, href }: { className?: string; href?: string }) {
  const classes = cn(
    "meta inline-flex items-center gap-1.5 rounded-full bg-surface px-2.5 py-1 font-semibold text-warning",
    href && "min-h-touch underline underline-offset-2 outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring",
    className,
  );
  const contenu = (
    <>
      <TriangleAlert aria-hidden="true" className="size-3.5 shrink-0 [stroke-width:1.75]" />
      {TEXTES_DOCUMENTS.contenuSuspect}
    </>
  );
  if (href) {
    return (
      <Link data-contenu-suspect href={href} className={classes}>
        {contenu}
      </Link>
    );
  }
  return (
    <span data-contenu-suspect className={classes}>
      {contenu}
    </span>
  );
}
