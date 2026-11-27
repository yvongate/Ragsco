"use client";

import { TEXTES_ACCUEIL } from "@/lib/messages";
import { cn } from "@/lib/utils";

// Suggestions de l'Accueil : boutons d'au moins 44 px, en colonne sur mobile, en grille sur grand
// écran. Un tap ou Entrée envoie directement la question (aucune suggestion de QCM).
export function Suggestions({
  surEnvoyer,
  desactive = false,
  className,
}: {
  surEnvoyer: (question: string) => void;
  /** Un envoi est en cours : les suggestions sont `aria-disabled` et n'envoient rien (pas de double envoi). */
  desactive?: boolean;
  className?: string;
}) {
  return (
    <ul
      aria-label={TEXTES_ACCUEIL.suggestionsLibelle}
      className={cn("grid grid-cols-1 gap-2 min-[821px]:grid-cols-2", className)}
    >
      {TEXTES_ACCUEIL.suggestions.map((question) => (
        <li key={question} className="flex">
          <button
            type="button"
            aria-disabled={desactive || undefined}
            onClick={() => {
              if (!desactive) surEnvoyer(question);
            }}
            className="body aria-disabled:opacity-50 min-h-touch w-full rounded-md border border-border bg-surface-raised px-4 py-2 text-left text-ink outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
          >
            {question}
          </button>
        </li>
      ))}
    </ul>
  );
}
