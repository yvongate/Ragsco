import { useId } from "react";
import { Lightbulb } from "lucide-react";
import { ContenuMarkdown } from "@/components/chat/markdown";
import { TEXTES_REPONSE } from "@/lib/messages";
import { cn } from "@/lib/utils";

/**
 * Bloc « Hors de vos cours » (story 9.3) : le complément tiré des connaissances du modèle. Distinct par le contour
 * pointillé, l'icône, le titre et la mention, jamais par la seule couleur. Aucune source : `texte` arrive sans `[n]`
 * (`lib/complement`) et le Markdown ne reçoit aucune source, donc ni chip ni citation.
 * La zone du texte est le seul `div` enfant direct : le curseur d'écriture (`curseur-ecriture`) s'y pose.
 */
export function BlocHorsCours({ texte, curseur = false }: { texte: string; curseur?: boolean }) {
  const idTitre = useId();
  return (
    <section
      aria-labelledby={idTitre}
      data-bloc-hors-cours=""
      data-curseur={curseur ? "" : undefined}
      className={cn(
        "mt-3 min-w-0 rounded-lg border-[1.5px] border-dashed border-border-strong p-4",
        curseur && "curseur-ecriture",
      )}
    >
      <h2 id={idTitre} className="label flex items-center gap-2 text-ink">
        <Lightbulb aria-hidden="true" className="size-4 shrink-0 [stroke-width:1.75]" />
        {TEXTES_REPONSE.horsCoursTitre}
      </h2>
      <p className="meta mt-1 mb-3 text-ink-muted">{TEXTES_REPONSE.horsCoursMention}</p>
      <div>
        <ContenuMarkdown texte={texte} />
      </div>
      <p className="sr-only select-none">{TEXTES_REPONSE.horsCoursFin}</p>
    </section>
  );
}
