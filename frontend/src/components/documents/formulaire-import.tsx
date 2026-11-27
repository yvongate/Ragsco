"use client";

import { useEffect, useId, useRef, useState } from "react";
import { CircleAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ErreurApi } from "@/lib/api/client";
import { listerMatieres, type DocumentListe, type Matiere } from "@/lib/documents/api";
import type { DepotExtrait } from "@/lib/documents/lot";
import { signalerConnexionExpiree } from "@/lib/auth/session";
import { TEXTES_DOCUMENTS, TEXTES_EXPIRATION, TEXTES_IMPORT_LOT } from "@/lib/messages";
import { LigneImport } from "./ligne-import";
import { useImportLot, type BilanLot } from "./use-import-lot";
import { ZoneDepot } from "./zone-depot";

// Formulaire d'import par lot (story 2.9), déplié dans la page (aucune fenêtre modale) : zone de dépôt,
// une ligne de préparation par fichier, envois l'un après l'autre. Un lot d'un seul fichier est le cas
// particulier de l'ancien formulaire (story 2.2).
export function FormulaireImport({
  onImporte,
  onFinLot,
  onFermer,
  depotInitial,
}: {
  onImporte: (document: DocumentListe) => void;
  onFinLot?: (bilan: BilanLot) => void;
  onFermer: () => void;
  depotInitial?: DepotExtrait;
}) {
  const id = useId();
  const [matieres, setMatieres] = useState<Matiere[]>([]);
  const [matieresEchec, setMatieresEchec] = useState(false);
  const titre = useRef<HTMLHeadingElement>(null);
  const racine = useRef<HTMLElement>(null);
  const statut = useRef<HTMLDivElement>(null);
  // Cible du focus après un retrait : cle de la ligne voisine, ou « choisir » s'il ne reste aucune ligne.
  const focusApres = useRef<string | null>(null);
  const lot = useImportLot({ onImporte, onFinLot, onVide: onFermer, depotInitial });

  useEffect(() => {
    titre.current?.focus();
  }, []);

  // Le bouton « Importer » se désactive au lancement : le focus passe au conteneur de statut du lot.
  useEffect(() => {
    if (lot.enCours) statut.current?.focus();
  }, [lot.enCours]);

  // Focus rendu après un retrait de ligne : ligne suivante, sinon précédente, sinon « Choisir des fichiers ».
  useEffect(() => {
    const cible = focusApres.current;
    if (!cible) return;
    focusApres.current = null;
    const element =
      cible === "choisir"
        ? racine.current?.querySelector<HTMLElement>('input[type="file"]')
        : racine.current?.querySelector<HTMLElement>(`[data-cle="${cible}"]`);
    (element ?? titre.current)?.focus();
  }, [lot.lignes]);

  const retirer = (cle: string) => {
    const i = lot.lignes.findIndex((l) => l.ligne.cle === cle);
    const voisine = lot.lignes[i + 1] ?? lot.lignes[i - 1];
    focusApres.current = voisine ? voisine.ligne.cle : "choisir";
    lot.retirer(cle);
  };

  useEffect(() => {
    const c = new AbortController();
    listerMatieres(c.signal).then(setMatieres, (e: unknown) => {
      if (!c.signal.aborted && !(e instanceof ErreurApi && e.code === "CONNEXION_EXPIREE")) setMatieresEchec(true);
    });
    return () => c.abort();
  }, []);

  const annuler = () => {
    lot.abandonner();
    onFermer();
  };

  return (
    <section ref={racine} aria-labelledby={`${id}-titre`} className="rounded-lg border border-border bg-surface-raised p-4 min-[821px]:p-6">
      <h2 id={`${id}-titre`} ref={titre} tabIndex={-1} className="title mb-4 text-ink outline-none">
        {TEXTES_DOCUMENTS.formulaireTitre}
      </h2>
      <div className="flex flex-col gap-4">
        <ZoneDepot surDepot={lot.ajouter} desactive={lot.enCours} />

        {lot.avis.length > 0 && (
          <div role="alert" className="flex flex-col gap-1">
            {lot.avis.map((a) => (
              <p key={a.cle} className="body flex items-center gap-2 text-ink">
                <CircleAlert aria-hidden="true" className="size-4 shrink-0 text-danger" />
                {a.texte}
              </p>
            ))}
          </div>
        )}

        {lot.lignes.length === 0 ? (
          <p className="body text-ink-muted">{TEXTES_IMPORT_LOT.aucunFichier}</p>
        ) : (
          <>
            {lot.lignes.length > 1 && (
              <label className="body flex min-h-touch items-center gap-3 text-ink">
                <input
                  type="checkbox"
                  checked={lot.appliquerATous}
                  disabled={lot.enCours}
                  onChange={(e) => lot.changerAppliquer(e.target.checked)}
                  className="size-5 shrink-0 accent-accent outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
                />
                {TEXTES_IMPORT_LOT.appliquerATous}
              </label>
            )}
            <ul aria-label={TEXTES_DOCUMENTS.formulaireTitre} className="flex flex-col gap-4">
              {lot.lignes.map(({ ligne, erreurLocale }) => (
                <LigneImport
                  key={ligne.cle}
                  ligne={ligne}
                  erreurLocale={erreurLocale}
                  matieres={matieres}
                  matieresEchec={matieresEchec}
                  actionsBloquees={lot.enCours}
                  surModifier={(patch) => lot.modifier(ligne.cle, patch)}
                  surRetirer={() => retirer(ligne.cle)}
                  surReessayer={() => lot.reessayer(ligne.cle)}
                />
              ))}
            </ul>
          </>
        )}

        <div ref={statut} tabIndex={-1} className="body text-ink-muted outline-none">
          {lot.enCours ? TEXTES_IMPORT_LOT.enCoursLot : null}
        </div>

        {lot.suspendu && (
          <div role="alert" className="body flex flex-wrap items-center gap-3 text-ink">
            <CircleAlert aria-hidden="true" className="size-5 shrink-0 text-warning" />
            <span>{TEXTES_IMPORT_LOT.suspendu}</span>
            <Button variant="secondary" onClick={() => void signalerConnexionExpiree()}>
              {TEXTES_EXPIRATION.bouton}
            </Button>
          </div>
        )}

        <div className="flex flex-wrap gap-3">
          <Button type="button" disabled={lot.nbEnvoyables === 0 || lot.enCours} onClick={lot.lancer}>
            {TEXTES_IMPORT_LOT.importerN(lot.nbEnvoyables)}
          </Button>
          <Button type="button" variant="secondary" onClick={annuler}>
            {TEXTES_DOCUMENTS.annuler}
          </Button>
        </div>
      </div>
    </section>
  );
}
