"use client";

import { useContext, useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { FileText, FileX, Sparkles, type LucideIcon } from "lucide-react";
import { ContextePanneau } from "@/components/sources/contexte-sources";
import { TEXTES_SOURCES } from "@/lib/messages";
import {
  coupureAuMilieu,
  estDocumentSupprime,
  nombreChipsVisibles,
  numeroDePage,
  titreAffiche,
  type SourceAffichee,
} from "@/lib/sources/presentation";
import { cn } from "@/lib/utils";

export const CLASSES_CHIP =
  "meta inline-flex min-h-touch max-w-full items-center gap-2 rounded-md border border-border-strong px-3 outline-none hover:shadow-elev-1 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring";

function Chip({
  source,
  actif,
  surOuvrir,
}: {
  source: SourceAffichee;
  actif: boolean;
  surOuvrir: (el: HTMLElement) => void;
}) {
  const page = numeroDePage(source.page_ou_section);
  // Troncature AU MILIEU : le début se tronque (points de suspension), la fin (extension) reste visible. Les deux
  // morceaux se suivent sans espace : le nom accessible est le nom complet du Document (texte, jamais HTML).
  const { debut, fin } = coupureAuMilieu(titreAffiche(source));
  if (estDocumentSupprime(source)) {
    // Document supprimé (story 3.14) : même gabarit, désactivée (`aria-disabled`, jamais `disabled` : elle garde le
    // focus et un appui ouvre la courte note, pas le panneau d'extrait). Icône `file-x` ET libellé : jamais la couleur
    // seule. Ni page, ni variante « Description générée ».
    return (
      <button
        type="button"
        aria-disabled="true"
        data-testid="source-chip-course-deleted"
        data-actif={actif ? "" : undefined}
        onClick={(e) => surOuvrir(e.currentTarget)}
        className={cn(CLASSES_CHIP, "border-border bg-surface text-ink-muted", actif && "outline-2 outline-offset-1 outline-accent-vis")}
      >
        <FileX aria-hidden="true" className="size-4 shrink-0 [stroke-width:1.75]" />
        <span data-testid="nom-chip" className="flex min-w-0 items-baseline">
          <span className="truncate">{debut}</span>
          {fin !== "" && <span className="shrink-0">{fin}</span>}
        </span>
        <span data-testid="libelle-document-supprime" className="shrink-0">
          {TEXTES_SOURCES.documentSupprime}
        </span>
      </button>
    );
  }
  return (
    <button
      type="button"
      aria-haspopup="dialog"
      data-actif={actif ? "" : undefined}
      onClick={(e) => surOuvrir(e.currentTarget)}
      className={cn(CLASSES_CHIP, "bg-accent-soft text-accent-ink", actif && "outline-2 outline-offset-1 outline-accent-vis")}
    >
      <FileText aria-hidden="true" className="size-4 shrink-0 [stroke-width:1.75]" />
      <span data-testid="nom-chip" className="flex min-w-0 items-baseline">
        <span className="truncate">{debut}</span>
        {fin !== "" && <span className="shrink-0">{fin}</span>}
      </span>
      {page !== null && <span className="shrink-0 tabular-nums">{TEXTES_SOURCES.pageCourte(page)}</span>}
      {source.type === "visuel" && (
        // Variante « Description générée » : icône ET libellé, jamais la couleur seule.
        <span
          data-testid="description-generee"
          className="inline-flex shrink-0 items-center gap-1 rounded-sm bg-surface px-1.5 text-ink"
        >
          <Sparkles aria-hidden="true" className="size-3.5 shrink-0 [stroke-width:1.75]" />
          {TEXTES_SOURCES.descriptionGeneree}
        </span>
      )}
    </button>
  );
}

// Groupe « Sources de cours » sous la Réponse terminée (`sources` de shadcn.io, version locale) : en-tête de
// liste lu par les lecteurs d'écran (`aria-labelledby`), une chip de 44 px par Source, 8 px d'écart, retour à la
// ligne sans défilement horizontal. Au-delà de 2 lignes (mesurées au rendu), un bouton « +N sources » déplie le
// reste. Aucune chip pendant la génération : le composant n'est monté qu'à la fin (voir `Reponse`).
export function SourcesDeCours({
  cle,
  sources,
  toutes,
}: {
  cle: string;
  sources: readonly SourceAffichee[];
  /** Toutes les Sources de la Réponse (cours puis web) : Précédent/Suivant du panneau les parcourt. */
  toutes?: readonly SourceAffichee[];
}) {
  return (
    <GroupeSources
      cle={cle}
      sources={sources}
      toutes={toutes ?? sources}
      titre={TEXTES_SOURCES.groupeCours}
      icone={FileText}
      testid="sources-de-cours"
      rendreChip={(s, actif, surOuvrir) => <Chip source={s} actif={actif} surOuvrir={surOuvrir} />}
    />
  );
}

/**
 * Groupe de chips générique (cours, web) : en-tête de liste nommant la liste, chips de 44 px, « +N sources » au-delà
 * de 2 lignes. Le panneau reçoit `toutes` les Sources de la Réponse ; le groupe n'affiche que `sources`.
 */
export function GroupeSources({
  cle,
  sources,
  toutes,
  titre,
  icone: Icone,
  testid,
  rendreChip,
}: {
  cle: string;
  sources: readonly SourceAffichee[];
  toutes: readonly SourceAffichee[];
  titre: string;
  icone: LucideIcon;
  testid: string;
  rendreChip: (source: SourceAffichee, actif: boolean, surOuvrir: (el: HTMLElement) => ReactNode | void) => ReactNode;
}) {
  const panneau = useContext(ContextePanneau);
  const idTitre = useId();
  const liste = useRef<HTMLUListElement>(null);
  const largeurMesuree = useRef(0);
  const [deplie, setDeplie] = useState(false);
  // `mesure` : toutes les chips (et un bouton « +N ») sont affichées le temps de mesurer leur largeur.
  const [mesure, setMesure] = useState(true);
  const [visibles, setVisibles] = useState<number | null>(null);
  const [listeMesuree, setListeMesuree] = useState(sources);
  if (listeMesuree !== sources) {
    setListeMesuree(sources);
    setMesure(true);
    setDeplie(false);
  }

  // Nouvelle liste de sources : repli et nouvelle mesure (les largeurs mémorisées ne valent plus).
  useLayoutEffect(() => {
    const ul = liste.current;
    if (!mesure || !ul) return;
    const chips = Array.from(ul.querySelectorAll<HTMLElement>("li[data-chip]"));
    const bouton = ul.querySelector<HTMLElement>("li[data-plus]");
    largeurMesuree.current = ul.clientWidth;
    setVisibles(
      nombreChipsVisibles(
        chips.map((c) => c.offsetWidth),
        bouton?.offsetWidth ?? 0,
        ul.clientWidth,
      ),
    );
    setMesure(false);
  }, [mesure, sources]);

  // Redimensionnement : nouvelle mesure (pas en boucle : seulement si la largeur du conteneur a changé).
  useEffect(() => {
    const ul = liste.current;
    if (!ul || typeof ResizeObserver === "undefined") return;
    const obs = new ResizeObserver(() => {
      if (ul.clientWidth !== largeurMesuree.current) setMesure(true);
    });
    obs.observe(ul);
    return () => obs.disconnect();
  }, []);

  const basculer = () => {
    if (deplie) setMesure(true); // repli : les lignes sont de nouveau comptées
    setDeplie(!deplie);
  };

  const replie = !mesure && !deplie && visibles !== null;
  const affichees = replie ? sources.slice(0, visibles) : sources;
  const masquees = sources.length - affichees.length;
  const bouton = (invisible: boolean) => (
    <li data-plus="" className={cn("max-w-full", invisible && "invisible")} aria-hidden={invisible ? "true" : undefined}>
      <button
        type="button"
        tabIndex={invisible ? -1 : undefined}
        aria-expanded={deplie}
        onClick={basculer}
        className={cn(CLASSES_CHIP, "bg-surface-raised text-ink")}
      >
        {deplie ? TEXTES_SOURCES.moinsDeSources : TEXTES_SOURCES.plusDeSources(invisible ? sources.length : masquees)}
      </button>
    </li>
  );

  return (
    <div data-testid={testid} className="anim-fondu mt-3 min-w-0">
      <p id={idTitre} className="meta mb-2 flex items-center gap-1.5 text-ink-muted">
        <Icone aria-hidden="true" className="size-3.5 shrink-0 [stroke-width:1.75]" />
        {titre}
      </p>
      <ul ref={liste} aria-labelledby={idTitre} className="flex list-none flex-wrap gap-2 p-0">
        {affichees.map((s) => (
          <li key={s.ordre} data-chip="" className="max-w-[min(100%,20rem)] min-w-0">
            {rendreChip(s, panneau?.actif?.sourceId === s.id, (el) => panneau?.ouvrir(cle, toutes, s.ordre, el))}
          </li>
        ))}
        {mesure && sources.length > 1 && bouton(true)}
        {!mesure && (replie || deplie) && bouton(false)}
      </ul>
    </div>
  );
}
