import type { ReactNode } from "react";
import { Clock, ShieldAlert } from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import { messagePourCode, retraitPourMotif, TEXTES_GARDE_FOUS, texteDecompte } from "@/lib/messages";
import { cn } from "@/lib/utils";

// Bandeau de garde-fou (story 5.3, UX-DR41) : fond neutre `warning-soft`, bordure `border`, rayon `md`. L'icône est seule
// teintée `warning` (jamais le fond ni le texte) ; jamais de rouge, jamais le nom d'une règle ni d'une catégorie.
// Trois variantes d'un même composant (aucun composant « limite atteinte » distinct) :
//  - `refus` : `shield-alert`, phrase unique pour toute catégorie refusée (`code` absent ou `REFUS_GARDE_FOU`), ou phrase
//    dédiée d'une question hors cadre (`code` = `HORS_CADRE`), bouton « Reformuler » (44 px) ;
//  - `limite` : `clock`, phrase courte et décompte « N s » (masqué aux lecteurs d'écran : annoncé une seule fois, pas chaque
//    seconde), ni « Reformuler » ni heure de reprise ;
//  - `retrait` (story 5.8) : `shield-alert`, phrase lue par `motif` (`lib/messages/`), remplace sur place le texte d'une Réponse
//    retirée ; « Reformuler » ou « Renvoyer » (nœud fourni par l'appelant) selon le motif, seulement quand l'appelant les donne.
// Le bandeau n'a pas de rôle vivant propre : la région `role="status"` qui le contient (permanente) l'annonce à l'apparition.
export type PropsBannerGuardrail =
  | { variante: "refus"; code?: string; surReformuler?: () => void; className?: string }
  | { variante: "limite"; restant: number; className?: string }
  | { variante: "retrait"; motif: string | null | undefined; surReformuler?: () => void; renvoyer?: ReactNode; className?: string };

export function BannerGuardrail(props: PropsBannerGuardrail) {
  const refus = props.variante !== "limite";
  const Icone = refus ? ShieldAlert : Clock;
  const retrait = props.variante === "retrait" ? retraitPourMotif(props.motif) : null;
  return (
    <div
      data-testid="banner-guardrail"
      data-variante={props.variante}
      className={cn("body flex items-start gap-3 rounded-md border border-border bg-warning-soft p-3 text-ink", props.className)}
    >
      <Icone aria-hidden="true" className="mt-0.5 size-5 shrink-0 text-warning [stroke-width:1.75]" />
      <div className="flex min-w-0 flex-col items-start gap-3">
        <p>
          {retrait
            ? retrait.texte
            : messagePourCode(props.variante === "refus" ? (props.code ?? "REFUS_GARDE_FOU") : "RATE_LIMITED")}
          {props.variante === "limite" && (
            <>
              {" "}
              <span aria-hidden="true" data-testid="decompte-limite" className="label tabular-nums">
                {texteDecompte(props.restant)}
              </span>
            </>
          )}
        </p>
        {props.variante === "refus" && props.surReformuler && (
          <button type="button" onClick={props.surReformuler} className={buttonVariants({ variant: "primary" })}>
            {TEXTES_GARDE_FOUS.reformuler}
          </button>
        )}
        {props.variante === "retrait" && retrait?.action === "reformuler" && props.surReformuler && (
          <button type="button" onClick={props.surReformuler} className={buttonVariants({ variant: "primary" })}>
            {TEXTES_GARDE_FOUS.reformuler}
          </button>
        )}
        {props.variante === "retrait" && retrait?.action === "renvoyer" && props.renvoyer}
      </div>
    </div>
  );
}
