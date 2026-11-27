"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Search, TriangleAlert, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { DocumentListe } from "@/lib/documents/api";
import type { DepotExtrait } from "@/lib/documents/lot";
import { estUuid } from "@/lib/documents/format";
import { retirerToastDiffere } from "@/lib/documents/toast-differe";
import { MESSAGES_SUPPRESSION, TEXTES_DOCUMENTS, TEXTES_SUPPRESSION, messagePourCode, resumeLot } from "@/lib/messages";
import { cn } from "@/lib/utils";
import { FormulaireImport } from "./formulaire-import";
import { TableauDocuments } from "./tableau-documents";
import { Toast } from "./toast";
import type { BilanLot } from "./use-import-lot";
import { ZoneDepot } from "./zone-depot";
import { useListeDocuments } from "./use-liste-documents";

function Squelette({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cn("pulse-lent rounded-md bg-border", className)} />;
}

export function SqueletteListe() {
  return (
    <div role="status" aria-label={TEXTES_DOCUMENTS.chargement} className="flex flex-col gap-3">
      {[0, 1, 2, 3].map((i) => (
        <Squelette key={i} className="h-12 w-full" />
      ))}
    </div>
  );
}

// Borne du chargement automatique en vue filtrée : 25 pages de 20 Documents.
const BORNE_DOCUMENTS_FILTRE = 25 * 20;

// Page « Documents » de l'administration : formulaire d'import déplié à la demande, recherche, liste
// triable et paginée, avec « Supprimer » sur chaque ligne (story 2.8). Le lien « Voir le document existant »
// (`?document=<uuid>`) filtre la liste sur ce Document.
export function PageDocuments() {
  // File de toasts : aucun message n'est perdu quand deux événements se suivent.
  const [file, setFile] = useState<{ message: string; id: number; visuel?: boolean }[]>([]);
  const compteurToast = useRef(0);
  // Annonces aux lecteurs d'écran : file (une entrée par fin d'indexation, jamais écrasée), vidée après lecture.
  const [annonces, setAnnonces] = useState<{ id: number; texte: string }[]>([]);
  const empiler = useCallback((message: string, visuel = false) => {
    compteurToast.current += 1;
    const id = compteurToast.current;
    setFile((f) => [...f, { message, id, visuel }]);
  }, []);
  // Message laissé par une page précédente (« Document supprimé » après une suppression depuis le détail).
  useEffect(() => {
    const differe = retirerToastDiffere();
    if (differe) empiler(differe);
  }, [empiler]);
  const surTermine = useCallback(
    (document: DocumentListe) => {
      empiler(TEXTES_DOCUMENTS.indexe(document.nom));
      compteurToast.current += 1;
      const id = compteurToast.current;
      setAnnonces((a) => [...a, { id, texte: TEXTES_DOCUMENTS.annonceIndexe(document.nom) }]);
    },
    [empiler],
  );
  const liste = useListeDocuments({ surTermine });
  useEffect(() => {
    if (annonces.length === 0) return;
    const minuteur = setTimeout(() => setAnnonces([]), 6_000);
    return () => clearTimeout(minuteur);
  }, [annonces]);
  const parametres = useSearchParams();
  const brut = parametres.get("document");
  const filtreId = estUuid(brut) ? brut : null;

  const [formulaireOuvert, setFormulaireOuvert] = useState(false);
  // Fichiers déposés ou choisis depuis l'état vide : le formulaire s'ouvre avec ces lignes.
  const [depotInitial, setDepotInitial] = useState<DepotExtrait | undefined>(undefined);
  const declencheur = useRef<HTMLButtonElement>(null);
  const retourFocus = useRef(false);

  const { items, curseur, etat, chargementPlus, chargerPlus, ajouterEnTete, retirerLigne, rechargement, echecPlus } =
    liste;
  const titre = useRef<HTMLHeadingElement>(null);
  // Ligne supprimée : retirée tout de suite, toast, focus sur le titre (le bouton a disparu avec la ligne).
  const surSupprime = useCallback(
    (id: string, introuvable: boolean) => {
      retirerLigne(id);
      empiler(introuvable ? MESSAGES_SUPPRESSION.DOCUMENT_INTROUVABLE : TEXTES_SUPPRESSION.supprime);
      setTimeout(() => titre.current?.focus(), 0);
    },
    [retirerLigne, empiler],
  );
  const visibles = filtreId ? items.filter((d) => d.id === filtreId) : items;

  // Filtre sur un Document existant : les pages suivantes sont chargées jusqu'à le trouver.
  useEffect(() => {
    if (
      filtreId &&
      etat === "ok" &&
      visibles.length === 0 &&
      curseur &&
      !chargementPlus &&
      !echecPlus &&
      items.length < BORNE_DOCUMENTS_FILTRE
    ) {
      chargerPlus();
    }
  }, [filtreId, etat, visibles.length, items.length, curseur, chargementPlus, echecPlus, chargerPlus]);

  // Focus rendu au déclencheur à la fermeture du formulaire.
  useEffect(() => {
    if (!formulaireOuvert && retourFocus.current) {
      retourFocus.current = false;
      (declencheur.current ?? titre.current)?.focus();
    }
  }, [formulaireOuvert]);

  const fermer = useCallback(() => {
    retourFocus.current = true;
    setFormulaireOuvert(false);
  }, []);

  // Chaque Document importé entre dans la liste (l'indexation prend le relais : la liste l'interroge) ;
  // la fin du lot est annoncée une seule fois (toast et lecteurs d'écran).
  const surImporte = useCallback((document: DocumentListe) => ajouterEnTete(document), [ajouterEnTete]);
  const surFinLot = useCallback(
    ({ importes, echecs }: BilanLot) => {
      const texte = resumeLot(importes, echecs);
      // Une seule annonce aux lecteurs d'écran : la région vivante ; le toast est visuel (aria-hidden).
      empiler(texte, true);
      compteurToast.current += 1;
      const id = compteurToast.current;
      setAnnonces((a) => [...a, { id, texte }]);
    },
    [empiler],
  );

  const ouvrir = () => {
    setDepotInitial(undefined);
    setFormulaireOuvert(true);
  };
  const ouvrirAvecDepot = (depot: DepotExtrait) => {
    if (depot.fichiers.length === 0 && depot.dossiers === 0) return; // rien d'exploitable : pas de formulaire vide
    setDepotInitial(depot);
    setFormulaireOuvert(true);
  };
  const rechercheActive = liste.qApplique.trim() !== "";
  const listeVide = etat === "ok" && !rechargement && items.length === 0 && !rechercheActive;

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 ref={titre} tabIndex={-1} className="display text-ink outline-none">
          {TEXTES_DOCUMENTS.titre}
        </h1>
        {!listeVide && !formulaireOuvert && (
          <Button ref={declencheur} aria-expanded={formulaireOuvert} onClick={ouvrir}>
            {TEXTES_DOCUMENTS.importer}
          </Button>
        )}
      </div>

      {formulaireOuvert && (
        <FormulaireImport onImporte={surImporte} onFinLot={surFinLot} onFermer={fermer} depotInitial={depotInitial} />
      )}

      <div className="relative">
        <label htmlFor="recherche-documents" className="sr-only">
          {TEXTES_DOCUMENTS.recherche}
        </label>
        <Search aria-hidden="true" className="pointer-events-none absolute left-3 top-3 size-5 text-ink-muted" />
        <input
          id="recherche-documents"
          type="search"
          value={liste.q}
          onChange={(e) => liste.setQ(e.target.value)}
          placeholder={TEXTES_DOCUMENTS.recherche}
          maxLength={100}
          className="input min-h-touch w-full rounded-md border border-border-strong bg-surface-raised py-2 pl-10 pr-12 text-ink outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring [&::-webkit-search-cancel-button]:hidden"
        />
        {liste.q !== "" && (
          <button
            type="button"
            aria-label={TEXTES_DOCUMENTS.effacerRecherche}
            onClick={liste.effacerRecherche}
            className="absolute right-0 top-0 flex size-touch items-center justify-center rounded-md text-ink-muted outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
          >
            <X aria-hidden="true" className="size-5" />
          </button>
        )}
      </div>

      {filtreId && (
        <div className="body flex flex-wrap items-center gap-3 text-ink">
          <span>{TEXTES_DOCUMENTS.filtreExistant}</span>
          <Link
            href="/admin/documents"
            className="inline-flex min-h-touch items-center text-accent-ink underline underline-offset-2 outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
          >
            {TEXTES_DOCUMENTS.afficherTous}
          </Link>
        </div>
      )}

      <div aria-live="polite" className="sr-only">
        {annonces.map((a) => (
          <p key={a.id}>{a.texte}</p>
        ))}
      </div>

      {liste.actualisationEchouee && (
        <div
          role="status"
          className="body flex items-center gap-2 rounded-md border border-border bg-surface px-4 py-3 text-ink"
        >
          <TriangleAlert aria-hidden="true" className="size-5 shrink-0 text-warning [stroke-width:1.75]" />
          <span>{TEXTES_DOCUMENTS.actualisationEchouee}</span>
        </div>
      )}

      {etat === "chargement" && <SqueletteListe />}

      {etat === "erreur" && (
        <div className="flex flex-wrap items-center gap-3">
          <p role="alert" className="body text-ink">
            {messagePourCode(liste.codeErreur)}
          </p>
          <Button variant="secondary" onClick={liste.reessayer}>
            {TEXTES_DOCUMENTS.reessayer}
          </Button>
        </div>
      )}

      {listeVide && (
        <div className="flex flex-col items-start gap-4 rounded-lg border border-border bg-surface p-6">
          <p className="body text-ink">{TEXTES_DOCUMENTS.aucunDocument}</p>
          {!formulaireOuvert && <ZoneDepot surDepot={ouvrirAvecDepot} />}
        </div>
      )}

      {etat === "ok" && !rechargement && items.length === 0 && rechercheActive && (
        <div className="flex flex-wrap items-center gap-3">
          <p className="body text-ink">{TEXTES_DOCUMENTS.aucunResultat}</p>
          <Button variant="secondary" onClick={liste.effacerRecherche}>
            {TEXTES_DOCUMENTS.effacerRecherche}
          </Button>
        </div>
      )}

      {etat === "ok" && items.length > 0 && (
        <>
          {filtreId && visibles.length === 0 && chargementPlus && <SqueletteListe />}
          {visibles.length > 0 && (
            <div aria-busy={rechargement || undefined}>
              <TableauDocuments
                documents={visibles}
                tri={liste.tri}
                sens={liste.sens}
                surTri={liste.trier}
                relancer={liste.relancer}
                surRefus={empiler}
                surSupprime={surSupprime}
              />
            </div>
          )}
          {filtreId && visibles.length === 0 && !chargementPlus && !echecPlus && (!curseur || items.length >= BORNE_DOCUMENTS_FILTRE) && (
            <p className="body text-ink">{TEXTES_DOCUMENTS.aucunResultat}</p>
          )}
          {!filtreId && curseur && (
            <div>
              <Button variant="secondary" disabled={chargementPlus} onClick={chargerPlus}>
                {TEXTES_DOCUMENTS.afficherPlus}
              </Button>
            </div>
          )}
          {echecPlus && (
            <div className="flex flex-wrap items-center gap-3">
              <p role="alert" className="body text-ink">
                {messagePourCode("ERREUR_INCONNUE")}
              </p>
              <Button variant="secondary" onClick={chargerPlus}>
                {TEXTES_DOCUMENTS.reessayer}
              </Button>
            </div>
          )}
        </>
      )}

      <Toast
        message={file[0]?.message ?? null}
        identifiant={file[0]?.id ?? 0}
        masqueAuxLecteurs={file[0]?.visuel}
        surFin={() => setFile((f) => f.slice(1))}
      />
    </div>
  );
}
