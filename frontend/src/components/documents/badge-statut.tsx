import { Check, Clock, Loader, XCircle, type LucideIcon } from "lucide-react";
import { TEXTES_DOCUMENTS, type StatutDocument } from "@/lib/messages";
import { cn } from "@/lib/utils";

// Badge de statut : pastille à fond neutre, toujours icône ET libellé. La teinte ne colore que
// l'icône et le texte (jetons de globals.css). L'icône « En cours » pulse lentement (absente sous
// mouvement réduit). Le dépliage de l'Échec et les actions arrivent aux stories 2.4 et 2.7.
const CONFIG: Record<StatutDocument, { icone: LucideIcon; teinte: string; anime?: boolean }> = {
  en_attente: { icone: Clock, teinte: "text-ink-muted" },
  en_cours: { icone: Loader, teinte: "text-accent-ink", anime: true },
  termine: { icone: Check, teinte: "text-success" },
  echec: { icone: XCircle, teinte: "text-danger" },
};

export function BadgeStatut({ statut, className }: { statut: StatutDocument; className?: string }) {
  const { icone: Icone, teinte, anime } = CONFIG[statut];
  return (
    <span
      data-statut={statut}
      className={cn("meta inline-flex items-center gap-1.5 rounded-full bg-surface px-2.5 py-1 font-semibold", teinte, className)}
    >
      <Icone aria-hidden="true" className={cn("size-3.5 shrink-0 [stroke-width:1.75]", anime && "pulse-lent")} />
      {TEXTES_DOCUMENTS.statuts[statut]}
    </span>
  );
}
