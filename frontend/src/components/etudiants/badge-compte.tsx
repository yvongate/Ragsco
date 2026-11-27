import { Ban, Check, ShieldCheck, type LucideIcon } from "lucide-react";
import { TEXTES_ETUDIANTS } from "@/lib/messages";
import type { CompteEtudiant } from "@/lib/etudiants/api";
import { cn } from "@/lib/utils";

// Badge de statut d'un compte : fond neutre, toujours icône ET libellé (jamais la couleur seule), même gabarit que le badge de
// statut des Documents. « Administrateur » prime sur « Actif » ; « Désactivé » se lit aussi dans l'interrupteur d'accès.
type Statut = keyof typeof TEXTES_ETUDIANTS.statuts;

const CONFIG: Record<Statut, { icone: LucideIcon; teinte: string }> = {
  actif: { icone: Check, teinte: "text-success" },
  desactive: { icone: Ban, teinte: "text-ink-muted" },
  administrateur: { icone: ShieldCheck, teinte: "text-accent-ink" },
};

export function statutDuCompte(compte: Pick<CompteEtudiant, "actif" | "est_administrateur">): Statut {
  if (compte.est_administrateur) return "administrateur";
  return compte.actif ? "actif" : "desactive";
}

export function BadgeCompte({ statut, className }: { statut: Statut; className?: string }) {
  const { icone: Icone, teinte } = CONFIG[statut];
  return (
    <span
      data-statut={statut}
      className={cn("meta inline-flex items-center gap-1.5 rounded-full bg-surface px-2.5 py-1 font-semibold", teinte, className)}
    >
      <Icone aria-hidden="true" className="size-3.5 shrink-0 [stroke-width:1.75]" />
      {TEXTES_ETUDIANTS.statuts[statut]}
    </span>
  );
}
