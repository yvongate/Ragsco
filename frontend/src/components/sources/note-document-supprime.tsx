"use client";

import { useEffect, useRef } from "react";
import { FileX, X } from "lucide-react";
import type { ControlePanneau } from "@/components/sources/contexte-sources";
import { echapIgnore, useCouche } from "@/lib/couches";
import { TEXTES_SOURCES } from "@/lib/messages";
import { titreAffiche, type SourceAffichee } from "@/lib/sources/presentation";

// Courte note d'une Source « document supprimé » (story 3.14) : « Document supprimé » et le nom du Document, sans Extrait,
// sans image, sans lien ni page cliquable. Ce n'est PAS le panneau d'extrait (aucun `dialog`, aucun voile, rien de rendu
// `inert`) : un seul élément à la fois, rendu à la place du panneau par `PanneauExtrait`. Le nom est une DONNÉE rendue
// comme TEXTE par React (échappé). Échap ou « Fermer la note » la ferme ; le focus revient au déclencheur.
export function NoteDocumentSupprime({ controle, source }: { controle: ControlePanneau; source: SourceAffichee }) {
  const estSommet = useCouche(true);
  const conteneur = useRef<HTMLDivElement>(null);

  useEffect(() => {
    conteneur.current?.focus();
    const retour = controle.declencheur;
    return () => {
      const el = retour.current;
      if (el && el.isConnected) el.focus();
      else controle.repliFocus()?.focus();
    };
    // Une seule fois par ouverture de la note.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const surTouche = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || echapIgnore(e) || !estSommet()) return;
      e.preventDefault();
      controle.fermer();
    };
    document.addEventListener("keydown", surTouche);
    return () => document.removeEventListener("keydown", surTouche);
  }, [estSommet, controle]);

  return (
    <div
      ref={conteneur}
      role="status"
      tabIndex={-1}
      data-testid="note-document-supprime"
      className="fixed inset-x-0 bottom-0 z-50 border-t border-border bg-surface-raised px-4 py-3 outline-none md:inset-x-auto md:right-4 md:bottom-4 md:w-panel md:max-w-full md:rounded-md md:border"
    >
      <div className="flex items-start gap-2">
        <FileX aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-ink-muted [stroke-width:1.75]" />
        <div className="min-w-0 flex-1">
          <p className="label text-ink">{TEXTES_SOURCES.documentSupprime}</p>
          <p data-testid="nom-document-supprime" className="meta break-words text-ink-muted">
            {titreAffiche(source)}
          </p>
        </div>
        <button
          type="button"
          aria-label={TEXTES_SOURCES.fermerNote}
          onClick={controle.fermer}
          className="inline-flex size-touch shrink-0 items-center justify-center rounded-md text-ink outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
        >
          <X aria-hidden="true" className="size-4 [stroke-width:1.75]" />
        </button>
      </div>
    </div>
  );
}
