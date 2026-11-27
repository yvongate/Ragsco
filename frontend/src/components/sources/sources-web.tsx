"use client";

import { ExternalLink, Globe } from "lucide-react";
import { CLASSES_CHIP, GroupeSources } from "@/components/sources/sources-de-cours";
import { TEXTES_SOURCES } from "@/lib/messages";
import { domaineWeb, titreAffiche, type SourceAffichee } from "@/lib/sources/presentation";
import { cn } from "@/lib/utils";

// Chip de Source web (story 3.11, `chip web` de DESIGN.md) : 44 px, icône `globe`, titre tronqué, domaine réel,
// icône `external-link` annoncée « lien externe », trait POINTILLÉ et fond neutre `surface`. Aucune couleur propre
// au web : l'icône, le trait et le libellé du groupe suffisent chacun à la distinguer d'une Source de cours.
function ChipWeb({
  source,
  actif,
  surOuvrir,
}: {
  source: SourceAffichee;
  actif: boolean;
  surOuvrir: (el: HTMLElement) => void;
}) {
  const domaine = domaineWeb(source);
  return (
    <button
      type="button"
      aria-haspopup="dialog"
      data-testid="chip-web"
      data-actif={actif ? "" : undefined}
      onClick={(e) => surOuvrir(e.currentTarget)}
      className={cn(CLASSES_CHIP, "max-w-full overflow-hidden border-dashed bg-surface text-ink", actif && "outline-2 outline-offset-1 outline-accent-vis")}
    >
      <Globe aria-hidden="true" className="size-4 shrink-0 [stroke-width:1.75]" />
      <span data-testid="titre-chip-web" className="min-w-0 truncate">
        {titreAffiche(source)}
      </span>
      {domaine !== "" && (
        <span data-testid="domaine-chip-web" className="max-w-[45%] min-w-0 truncate text-ink-muted">
          {domaine}
        </span>
      )}
      <ExternalLink aria-hidden="true" className="size-3.5 shrink-0 [stroke-width:1.75]" />
      <span className="sr-only">, {TEXTES_SOURCES.lienExterne}</span>
    </button>
  );
}

/** Groupe « Complément web — hors des cours », APRÈS « Sources de cours » : jamais de chip web dans le groupe de cours. */
export function SourcesWeb({
  cle,
  sources,
  toutes,
}: {
  cle: string;
  sources: readonly SourceAffichee[];
  toutes?: readonly SourceAffichee[];
}) {
  return (
    <GroupeSources
      cle={cle}
      sources={sources}
      toutes={toutes ?? sources}
      titre={TEXTES_SOURCES.groupeWeb}
      icone={Globe}
      testid="sources-web"
      rendreChip={(s, actif, surOuvrir) => <ChipWeb source={s} actif={actif} surOuvrir={surOuvrir} />}
    />
  );
}
