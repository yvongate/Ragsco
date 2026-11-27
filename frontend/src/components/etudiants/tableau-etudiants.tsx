"use client";

import { ArrowDown, ArrowUp, ArrowUpDown } from "lucide-react";
import type { CompteEtudiant, SensTri, TriEtudiants } from "@/lib/etudiants/api";
import { formaterDerniereConnexion } from "@/lib/etudiants/format";
import { TEXTES_ETUDIANTS } from "@/lib/messages";
import { cn } from "@/lib/utils";
import { ActionAcces } from "./action-acces";
import { BadgeCompte, statutDuCompte } from "./badge-compte";

// Tableau admin : en-têtes `label`, lignes de 48 px, séparateurs `border`, sans zébrage. À 820 px et moins, chaque ligne devient
// une liste compacte à deux niveaux (adresse et statut, puis dernière connexion et nombre de questions) suivie de l'accès, sans
// défilement horizontal. Mobile d'abord : les classes `min-[821px]:` rétablissent la mise en page tabulaire.
const GRILLE =
  "grid grid-cols-6 items-center gap-x-3 min-[821px]:grid-cols-[minmax(0,2.6fr)_8.5rem_minmax(0,1.6fr)_5.5rem_minmax(0,12.5rem)]";

function EnTete({ tri, sens, surTri }: { tri: TriEtudiants; sens: SensTri; surTri: (c: TriEtudiants) => void }) {
  const colonne = (cle: TriEtudiants) => {
    const actif = tri === cle;
    const Fleche = !actif ? ArrowUpDown : sens === "asc" ? ArrowUp : ArrowDown;
    return (
      <div
        role="columnheader"
        aria-sort={actif ? (sens === "asc" ? "ascending" : "descending") : undefined}
        className="col-span-3 min-w-0 min-[821px]:col-span-1"
      >
        <button
          type="button"
          onClick={() => surTri(cle)}
          aria-label={TEXTES_ETUDIANTS.trierPar(TEXTES_ETUDIANTS.colonnes[cle])}
          className="label inline-flex min-h-touch max-w-full items-center gap-1.5 rounded-md text-ink outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring min-[821px]:px-1"
        >
          <span className="truncate">{TEXTES_ETUDIANTS.colonnes[cle]}</span>
          <Fleche aria-hidden="true" className="size-3.5 shrink-0 text-ink-muted [stroke-width:1.75]" />
        </button>
      </div>
    );
  };
  const simple = (libelle: string) => (
    <div role="columnheader" className="label hidden min-w-0 truncate text-ink min-[821px]:block">
      {libelle}
    </div>
  );
  return (
    <div role="row" className={cn(GRILLE, "gap-y-1 border-b border-border pb-2 min-[821px]:pb-0")}>
      {colonne("adresse")}
      {simple(TEXTES_ETUDIANTS.colonnes.statut)}
      {colonne("derniere_connexion")}
      {simple(TEXTES_ETUDIANTS.colonnes.questions)}
      {simple(TEXTES_ETUDIANTS.colonnes.acces)}
    </div>
  );
}

function Ligne({ compte, surMisAJour }: { compte: CompteEtudiant; surMisAJour: (c: CompteEtudiant, actif: boolean) => void }) {
  return (
    <div
      role="row"
      data-testid="ligne-etudiant"
      className={cn(GRILLE, "gap-y-1 border-b border-border py-3 hover:bg-surface min-[821px]:min-h-12 min-[821px]:py-1")}
    >
      <div role="cell" className="col-span-4 min-w-0 min-[821px]:col-span-1">
        <p title={compte.email} className="body truncate font-semibold text-ink min-[821px]:font-normal">
          {compte.email}
        </p>
        {compte.nom && (
          <p title={compte.nom} className="meta truncate text-ink-muted">
            {compte.nom}
          </p>
        )}
      </div>
      <div role="cell" className="col-span-2 row-start-1 justify-self-end min-[821px]:col-span-1 min-[821px]:col-start-2 min-[821px]:justify-self-start">
        <BadgeCompte statut={statutDuCompte(compte)} />
      </div>
      <div
        role="cell"
        className="meta tabular-nums col-span-3 text-ink-muted min-[821px]:body min-[821px]:col-span-1 min-[821px]:col-start-3 min-[821px]:row-start-1 min-[821px]:text-ink"
      >
        {compte.derniere_connexion ? (
          <time dateTime={compte.derniere_connexion}>{formaterDerniereConnexion(compte.derniere_connexion)}</time>
        ) : (
          formaterDerniereConnexion(null)
        )}
      </div>
      <div
        role="cell"
        className="meta tabular-nums col-span-3 justify-self-end text-ink-muted min-[821px]:body min-[821px]:col-span-1 min-[821px]:col-start-4 min-[821px]:row-start-1 min-[821px]:justify-self-start min-[821px]:text-ink"
      >
        <span className="min-[821px]:hidden">{TEXTES_ETUDIANTS.nbQuestions(compte.nb_questions)}</span>
        <span className="hidden min-[821px]:inline">{compte.nb_questions}</span>
      </div>
      <div role="cell" className="col-span-6 justify-self-end min-[821px]:col-span-1 min-[821px]:col-start-5 min-[821px]:row-start-1">
        <ActionAcces compte={compte} surMisAJour={surMisAJour} />
      </div>
    </div>
  );
}

export function TableauEtudiants({
  comptes,
  tri,
  sens,
  surTri,
  surMisAJour,
}: {
  comptes: CompteEtudiant[];
  tri: TriEtudiants;
  sens: SensTri;
  surTri: (c: TriEtudiants) => void;
  surMisAJour: (compte: CompteEtudiant, actif: boolean) => void;
}) {
  return (
    <div role="table" aria-label={TEXTES_ETUDIANTS.liste} className="w-full">
      <div role="rowgroup">
        <EnTete tri={tri} sens={sens} surTri={surTri} />
      </div>
      <div role="rowgroup">
        {comptes.map((c) => (
          <Ligne key={c.id} compte={c} surMisAJour={surMisAJour} />
        ))}
      </div>
    </div>
  );
}
