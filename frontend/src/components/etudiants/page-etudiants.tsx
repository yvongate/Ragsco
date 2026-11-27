"use client";

import { useCallback, useState } from "react";
import { Search, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Toast } from "@/components/documents/toast";
import type { CompteEtudiant } from "@/lib/etudiants/api";
import { LONGUEUR_MAX_RECHERCHE } from "@/lib/etudiants/api";
import { TEXTES_ETUDIANTS, messagePourCode } from "@/lib/messages";
import { cn } from "@/lib/utils";
import { TableauEtudiants } from "./tableau-etudiants";
import { useListeEtudiants } from "./use-liste-etudiants";

function Squelette({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cn("pulse-lent rounded-md bg-border", className)} />;
}

export function SqueletteEtudiants() {
  return (
    <div role="status" aria-label={TEXTES_ETUDIANTS.chargement} className="flex flex-col gap-3">
      {[0, 1, 2, 3].map((i) => (
        <Squelette key={i} className="h-12 w-full" />
      ))}
    </div>
  );
}

// Page « Étudiants » de l'administration (stories 6.2 et 6.3) : liste triable et paginée des comptes, recherche d'une adresse
// (relancée côté serveur), accès activé ou désactivé avec confirmation. Jamais de contenu de Session.
export function PageEtudiants() {
  const liste = useListeEtudiants();
  const [toast, setToast] = useState<{ message: string; id: number } | null>(null);
  const { items, curseur, etat, chargementPlus, chargerPlus, echecPlus, rechargement, remplacerLigne } = liste;

  const surMisAJour = useCallback(
    (compte: CompteEtudiant, actif: boolean) => {
      remplacerLigne(compte);
      setToast((t) => ({
        message: actif ? TEXTES_ETUDIANTS.compteReactive : TEXTES_ETUDIANTS.compteDesactive,
        id: (t?.id ?? 0) + 1,
      }));
    },
    [remplacerLigne],
  );

  const rechercheActive = liste.qApplique.trim() !== "";
  const sansEtudiant = etat === "ok" && !rechargement && !rechercheActive && !curseur && items.every((c) => c.est_administrateur);

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <h1 className="display text-ink">{TEXTES_ETUDIANTS.titre}</h1>
        <p className="body text-ink-muted">{TEXTES_ETUDIANTS.introduction}</p>
      </div>

      <div className="relative">
        <label htmlFor="recherche-etudiants" className="sr-only">
          {TEXTES_ETUDIANTS.recherche}
        </label>
        <Search aria-hidden="true" className="pointer-events-none absolute left-3 top-3 size-5 text-ink-muted" />
        <input
          id="recherche-etudiants"
          type="search"
          value={liste.q}
          onChange={(e) => liste.setQ(e.target.value)}
          placeholder={TEXTES_ETUDIANTS.recherche}
          maxLength={LONGUEUR_MAX_RECHERCHE}
          autoComplete="off"
          className="input min-h-touch w-full rounded-md border border-border-strong bg-surface-raised py-2 pl-10 pr-12 text-ink outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring [&::-webkit-search-cancel-button]:hidden"
        />
        {liste.q !== "" && (
          <button
            type="button"
            aria-label={TEXTES_ETUDIANTS.effacerRecherche}
            onClick={liste.effacerRecherche}
            className="absolute right-0 top-0 flex size-touch items-center justify-center rounded-md text-ink-muted outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
          >
            <X aria-hidden="true" className="size-5" />
          </button>
        )}
      </div>

      {etat === "chargement" && <SqueletteEtudiants />}

      {etat === "erreur" && (
        <div className="flex flex-wrap items-center gap-3">
          <p role="alert" className="body text-ink">
            {messagePourCode(liste.codeErreur)}
          </p>
          <Button variant="secondary" onClick={liste.reessayer}>
            {TEXTES_ETUDIANTS.reessayer}
          </Button>
        </div>
      )}

      {sansEtudiant && (
        <div className="rounded-lg border border-border bg-surface p-6">
          <p className="body text-ink">{TEXTES_ETUDIANTS.aucunEtudiant}</p>
        </div>
      )}

      {etat === "ok" && !rechargement && items.length === 0 && rechercheActive && (
        <div className="flex flex-wrap items-center gap-3">
          <p className="body text-ink">{TEXTES_ETUDIANTS.aucunResultat}</p>
          <Button variant="secondary" onClick={liste.effacerRecherche}>
            {TEXTES_ETUDIANTS.effacerRecherche}
          </Button>
        </div>
      )}

      {etat === "ok" && items.length > 0 && !sansEtudiant && (
        <>
          <div aria-busy={rechargement || undefined}>
            <TableauEtudiants
              comptes={items}
              tri={liste.tri}
              sens={liste.sens}
              surTri={liste.trier}
              surMisAJour={surMisAJour}
            />
          </div>
          {curseur && (
            <div>
              <Button variant="secondary" disabled={chargementPlus} onClick={chargerPlus}>
                {TEXTES_ETUDIANTS.afficherPlus}
              </Button>
            </div>
          )}
          {echecPlus && (
            <div className="flex flex-wrap items-center gap-3">
              <p role="alert" className="body text-ink">
                {messagePourCode("ERREUR_INCONNUE")}
              </p>
              <Button variant="secondary" onClick={chargerPlus}>
                {TEXTES_ETUDIANTS.reessayer}
              </Button>
            </div>
          )}
        </>
      )}

      <Toast message={toast?.message ?? null} identifiant={toast?.id ?? 0} surFin={() => setToast(null)} />
    </div>
  );
}
