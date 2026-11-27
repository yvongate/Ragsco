"use client";

import { useEffect, useId, useState, useSyncExternalStore, type DragEvent } from "react";
import { contientDesFichiers, extraireDepot, LIMITE_FICHIERS_PAR_LOT, type DepotExtrait } from "@/lib/documents/lot";
import { TAILLE_MAX_OCTETS } from "@/lib/documents/api";
import { TEXTES_IMPORT_LOT } from "@/lib/messages";
import { cn } from "@/lib/utils";

const POINTEUR_FIN = "(pointer: fine)";

function abonnerPointeur(rappel: () => void) {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return () => {};
  const media = window.matchMedia(POINTEUR_FIN);
  media.addEventListener("change", rappel);
  return () => media.removeEventListener("change", rappel);
}
const pointeurFin = () => typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia(POINTEUR_FIN).matches;

// Zone de dépôt (pointeur fin seulement : le glisser-déposer n'est pas annoncé sur mobile) et bouton
// « Choisir des fichiers » (sélection multiple), qui produit exactement le même dépôt.
export function ZoneDepot({ surDepot, desactive = false }: { surDepot: (depot: DepotExtrait) => void; desactive?: boolean }) {
  const fin = useSyncExternalStore(abonnerPointeur, pointeurFin, () => false);
  const [survol, setSurvol] = useState(false);
  const idChamp = useId();
  const idAide = useId();

  // Dépôt manqué : tant que la zone existe, un fichier lâché à côté n'ouvre pas le PDF dans l'onglet.
  useEffect(() => {
    if (!fin) return;
    const empecher = (e: Event) => {
      if (contientDesFichiers((e as globalThis.DragEvent).dataTransfer)) e.preventDefault();
    };
    window.addEventListener("dragover", empecher);
    window.addEventListener("drop", empecher);
    return () => {
      window.removeEventListener("dragover", empecher);
      window.removeEventListener("drop", empecher);
    };
  }, [fin]);

  const surGlissement = (e: DragEvent<HTMLDivElement>) => {
    if (desactive || !contientDesFichiers(e.dataTransfer)) return; // texte, lien : ignoré
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
    setSurvol(true);
  };
  const surSortie = (e: DragEvent<HTMLDivElement>) => {
    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setSurvol(false);
  };
  const surDepotZone = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault(); // le navigateur n'ouvre jamais le fichier déposé
    setSurvol(false);
    if (!contientDesFichiers(e.dataTransfer)) return;
    surDepot(extraireDepot(e.dataTransfer));
  };

  const bouton = (
    <>
      <input
        id={idChamp}
        type="file"
        multiple
        accept=".pdf,application/pdf"
        disabled={desactive}
        aria-describedby={idAide}
        onChange={(e) => {
          const fichiers = Array.from(e.target.files ?? []);
          e.target.value = ""; // le même fichier peut être choisi de nouveau
          if (fichiers.length > 0) surDepot({ fichiers, dossiers: 0 });
        }}
        className="peer sr-only"
      />
      <label
        htmlFor={idChamp}
        className="label inline-flex min-h-touch cursor-pointer items-center justify-center rounded-md border border-border-strong bg-surface-raised px-4 text-ink peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-focus-ring peer-disabled:pointer-events-none peer-disabled:opacity-50 hover:bg-surface"
      >
        {TEXTES_IMPORT_LOT.choisir}
      </label>
    </>
  );
  const aide = (
    <p id={idAide} className="meta text-ink-muted">
      {TEXTES_IMPORT_LOT.aide(TAILLE_MAX_OCTETS / (1024 * 1024), LIMITE_FICHIERS_PAR_LOT)}
    </p>
  );

  if (!fin) {
    return (
      <div className="flex flex-col items-start gap-1.5">
        {bouton}
        {aide}
      </div>
    );
  }
  return (
    <div
      role="group"
      aria-label={TEXTES_IMPORT_LOT.zoneTitre}
      data-survol={survol || undefined}
      onDragEnter={surGlissement}
      onDragOver={surGlissement}
      onDragLeave={surSortie}
      onDrop={surDepotZone}
      className={cn(
        "flex flex-col items-center gap-3 rounded-lg border-[1.5px] border-dashed border-border-strong p-6 text-center",
        survol ? "bg-accent-soft" : "bg-surface-raised",
      )}
    >
      <p className="body text-ink">{survol ? TEXTES_IMPORT_LOT.zoneSurvol : TEXTES_IMPORT_LOT.zoneRepos}</p>
      {bouton}
      {aide}
    </div>
  );
}
