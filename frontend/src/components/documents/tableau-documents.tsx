"use client";

import { useId, useState } from "react";
import Link from "next/link";
import { ArrowDown, ArrowUp, ArrowUpDown, ChevronDown, ChevronRight } from "lucide-react";
import type { DocumentListe, SensTri, TriDocuments } from "@/lib/documents/api";
import { estUuid, etiquetteFormat, formaterDate, formaterTaille } from "@/lib/documents/format";
import { TEXTES_DOCUMENTS } from "@/lib/messages";
import { cn } from "@/lib/utils";
import { BadgeStatut } from "./badge-statut";
import { DetailEchec, type Relancer } from "./detail-echec";
import { PastilleContenuSuspect } from "./pastille-contenu-suspect";
import { ProgressionIndexation } from "./progression-indexation";
import { ActionSupprimer } from "./action-supprimer";

// Tableau admin : en-têtes `label`, lignes de 48 px, séparateurs `border`, sans zébrage. À 820 px et
// moins, chaque ligne devient une liste compacte à deux niveaux (nom + statut, puis Matière, taille,
// date) sans défilement horizontal ; Catégorie et Format ne sont affichés qu'à 821 px et plus.
// Mobile d'abord : les classes `min-[821px]:` rétablissent la mise en page tabulaire.
const GRILLE =
  "grid grid-cols-6 items-center gap-x-3 min-[821px]:grid-cols-[minmax(0,2.4fr)_minmax(0,1.4fr)_minmax(0,1.2fr)_4rem_5.5rem_7rem_8.5rem_2.75rem]";

function EnTete({
  tri,
  sens,
  surTri,
}: {
  tri: TriDocuments;
  sens: SensTri;
  surTri: (c: TriDocuments) => void;
}) {
  const colonne = (cle: TriDocuments, ordre: string) => {
    const actif = tri === cle;
    const Fleche = !actif ? ArrowUpDown : sens === "asc" ? ArrowUp : ArrowDown;
    return (
      <div
        key={cle}
        role="columnheader"
        aria-sort={actif ? (sens === "asc" ? "ascending" : "descending") : undefined}
        className={cn("min-w-0", ordre)}
      >
        <button
          type="button"
          onClick={() => surTri(cle)}
          aria-label={TEXTES_DOCUMENTS.trierPar(TEXTES_DOCUMENTS.colonnes[cle])}
          className="label inline-flex min-h-touch max-w-full items-center gap-1.5 rounded-md text-ink outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring min-[821px]:px-1"
        >
          <span className="truncate">{TEXTES_DOCUMENTS.colonnes[cle]}</span>
          <Fleche aria-hidden="true" className="size-3.5 shrink-0 text-ink-muted [stroke-width:1.75]" />
        </button>
      </div>
    );
  };
  const simple = (libelle: string, classe: string) => (
    <div role="columnheader" className={cn("label hidden min-w-0 truncate text-ink min-[821px]:block", classe)}>
      {libelle}
    </div>
  );
  return (
    <div role="row" className={cn(GRILLE, "border-b border-border gap-y-1 pb-2 min-[821px]:pb-0")}>
      {colonne("nom", "col-span-6 min-[821px]:col-span-1")}
      {colonne("matiere", "col-span-3 min-[821px]:col-span-1")}
      {simple(TEXTES_DOCUMENTS.colonnes.categorie, "")}
      {simple(TEXTES_DOCUMENTS.colonnes.format, "")}
      {simple(TEXTES_DOCUMENTS.colonnes.taille, "")}
      {colonne("importe_le", "col-span-3 min-[821px]:col-span-1")}
      {colonne("statut", "col-span-6 min-[821px]:col-span-1")}
      <div role="columnheader" className="hidden min-[821px]:block">
        <span className="sr-only">{TEXTES_DOCUMENTS.colonnes.actions}</span>
      </div>
    </div>
  );
}

function Ligne({
  document,
  relancer,
  surRefus,
  surSupprime,
}: {
  document: DocumentListe;
  relancer: Relancer;
  surRefus?: (message: string) => void;
  surSupprime?: (id: string, introuvable: boolean) => void;
}) {
  const [ouvert, setOuvert] = useState(false);
  const panneau = useId();
  const enEchec = document.statut === "echec";
  // Le panneau se referme dès que la ligne n'est plus en échec (relance, puis nouvel échec : fermé).
  if (ouvert && !enEchec) setOuvert(false);
  const deplie = ouvert && enEchec;
  return (
    <>
    <div
      role="row"
      data-testid="ligne-document"
      className={cn(GRILLE, "relative gap-y-1 border-b border-border py-3 hover:bg-surface min-[821px]:min-h-12 min-[821px]:py-1")}
    >
      <div role="cell" title={document.nom} className="body col-span-4 min-w-0 truncate font-semibold text-ink min-[821px]:col-span-1 min-[821px]:font-normal">
        {document.nom}
        {/* Lien étendu : toute la ligne mène au détail ; les contrôles de la ligne restent au-dessus (z-10). */}
        {estUuid(document.id) && (
          <Link
            href={`/admin/documents/${encodeURIComponent(document.id)}`}
            aria-label={`${TEXTES_DOCUMENTS.voirDetail} : ${document.nom}`}
            className="absolute inset-0 outline-none focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus-ring"
          />
        )}
      </div>
      <div
        role="cell"
        className="relative z-10 col-span-2 row-start-1 justify-self-end min-[821px]:col-span-1 min-[821px]:col-start-7 min-[821px]:justify-self-start"
      >
        <div className="flex flex-col items-end gap-1 min-[821px]:items-start">
          <BadgeStatut statut={document.statut} />
          {document.contenu_suspect && <PastilleContenuSuspect href={estUuid(document.id) ? `/admin/documents/${encodeURIComponent(document.id)}#quarantaine` : undefined} />}
          {document.statut === "en_cours" && (
            <ProgressionIndexation nom={document.nom} progression={document.progression} />
          )}
          {enEchec && (
            <button
              type="button"
              aria-expanded={deplie}
              aria-controls={deplie ? panneau : undefined}
              aria-label={`${deplie ? TEXTES_DOCUMENTS.masquerEchec : TEXTES_DOCUMENTS.voirEchec} : ${document.nom}`}
              onClick={() => setOuvert((o) => !o)}
              className="meta inline-flex min-h-touch items-center gap-1 rounded-md text-accent-ink underline underline-offset-2 outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
            >
              {deplie ? (
                <ChevronDown aria-hidden="true" className="size-3.5 shrink-0 [stroke-width:1.75]" />
              ) : (
                <ChevronRight aria-hidden="true" className="size-3.5 shrink-0 [stroke-width:1.75]" />
              )}
              {deplie ? TEXTES_DOCUMENTS.masquerEchec : TEXTES_DOCUMENTS.voirEchec}
            </button>
          )}
        </div>
      </div>
      <div role="cell" title={document.matiere} className="meta col-span-3 min-w-0 truncate text-ink-muted min-[821px]:body min-[821px]:col-span-1 min-[821px]:col-start-2 min-[821px]:row-start-1 min-[821px]:text-ink">
        {document.matiere}
      </div>
      <div role="cell" className="body hidden min-w-0 truncate text-ink min-[821px]:col-start-3 min-[821px]:row-start-1 min-[821px]:block">
        {TEXTES_DOCUMENTS.categories[document.categorie]}
      </div>
      <div role="cell" className="body hidden text-ink min-[821px]:col-start-4 min-[821px]:row-start-1 min-[821px]:block">
        {etiquetteFormat(document.format)}
      </div>
      <div role="cell" className="meta tabular-nums col-span-1 text-ink-muted min-[821px]:body min-[821px]:col-start-5 min-[821px]:row-start-1 min-[821px]:text-ink">
        {formaterTaille(document.taille_octets)}
      </div>
      <div role="cell" className="meta tabular-nums col-span-2 justify-self-end text-ink-muted min-[821px]:body min-[821px]:col-span-1 min-[821px]:col-start-6 min-[821px]:row-start-1 min-[821px]:justify-self-start min-[821px]:text-ink">
        {formaterDate(document.importe_le)}
      </div>
      {surSupprime && (
        <div
          role="cell"
          className="relative z-10 col-span-6 justify-self-end min-[821px]:col-span-1 min-[821px]:col-start-8 min-[821px]:row-start-1 min-[821px]:justify-self-center"
        >
          <ActionSupprimer
            id={document.id}
            nom={document.nom}
            compact
            surSupprime={({ introuvable }) => surSupprime(document.id, introuvable)}
          />
        </div>
      )}
    </div>
    {deplie && (
      <div role="row" className="border-b border-border py-3">
        <div role="cell" aria-colspan={7}>
          <DetailEchec document={document} identifiant={panneau} relancer={relancer} surRefus={surRefus} />
        </div>
      </div>
    )}
    </>
  );
}

export function TableauDocuments({
  documents,
  tri,
  sens,
  surTri,
  relancer,
  surRefus,
  surSupprime,
}: {
  documents: DocumentListe[];
  tri: TriDocuments;
  sens: SensTri;
  surTri: (c: TriDocuments) => void;
  relancer: Relancer;
  surRefus?: (message: string) => void;
  surSupprime?: (id: string, introuvable: boolean) => void;
}) {
  return (
    <div role="table" aria-label={TEXTES_DOCUMENTS.liste} className="w-full">
      <div role="rowgroup">
        <EnTete tri={tri} sens={sens} surTri={surTri} />
      </div>
      <div role="rowgroup">
        {documents.map((d) => (
          <Ligne key={d.id} document={d} relancer={relancer} surRefus={surRefus} surSupprime={surSupprime} />
        ))}
      </div>
    </div>
  );
}
