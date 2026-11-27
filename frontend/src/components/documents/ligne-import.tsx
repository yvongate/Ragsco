"use client";

import { useEffect, useId, useRef, useState } from "react";
import Link from "next/link";
import { Check, CircleAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DELAI_REVEIL_MS } from "@/lib/api/client";
import { LONGUEUR_MAX_DESCRIPTION, LONGUEUR_MAX_MATIERE, LONGUEUR_MAX_NOM, type Matiere } from "@/lib/documents/api";
import { estUuid, formaterTaille } from "@/lib/documents/format";
import {
  MATIERE_NOUVELLE,
  estRelancable,
  estVerrouillee,
  type ErreurLigne,
  type LigneLot,
} from "@/lib/documents/lot";
import {
  TEXTES_DOCUMENTS,
  TEXTES_IMPORT_LOT,
  TEXTES_REVEIL,
  messagePourCode,
  messagePourImport,
  messagePourLot,
} from "@/lib/messages";
import { cn } from "@/lib/utils";
import type { ModificationLigne } from "./use-import-lot";

const CATEGORIES = Object.keys(TEXTES_DOCUMENTS.categories) as (keyof typeof TEXTES_DOCUMENTS.categories)[];

const CHAMP =
  "input min-h-touch w-full rounded-md border border-border-strong bg-surface-raised px-3 py-2 text-ink outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring aria-[invalid=true]:border-danger";

export function texteErreurLigne({ code, formatDetecte }: ErreurLigne): string {
  return messagePourLot(code) ?? messagePourImport(code, formatDetecte) ?? messagePourCode(code);
}

export function BarreProgression({ valeur, libelle }: { valeur: number; libelle: string }) {
  const remplissage = useRef<HTMLDivElement>(null);
  // Largeur posée en JavaScript (propriété CSS personnalisée) : aucun attribut `style` dans le HTML
  // rendu côté serveur, la CSP reste sans `unsafe-inline`.
  useEffect(() => {
    remplissage.current?.style.setProperty("--progression", `${valeur}%`);
  }, [valeur]);
  return (
    <div
      role="progressbar"
      aria-label={libelle}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={valeur}
      className="h-1 w-full overflow-hidden rounded-full bg-border"
    >
      <div ref={remplissage} className="h-full w-[var(--progression,0%)] rounded-full bg-accent-vis" />
    </div>
  );
}

function MessageChamp({ id, children }: { id: string; children: string }) {
  return (
    <p id={id} className="meta flex items-center gap-2 text-ink">
      <CircleAlert aria-hidden="true" className="size-4 shrink-0 text-danger" />
      {children}
    </p>
  );
}

// Une ligne de préparation : le formulaire de la story 2.2 pour un fichier, son état d'envoi et son résultat.
// Tous les champs se rangent en une colonne ; le bloc de champs est verrouillé pendant et après l'envoi.
export function LigneImport({
  ligne,
  erreurLocale,
  matieres,
  matieresEchec,
  actionsBloquees,
  surModifier,
  surRetirer,
  surReessayer,
}: {
  ligne: LigneLot;
  erreurLocale: ErreurLigne | null;
  matieres: Matiere[];
  matieresEchec: boolean;
  actionsBloquees: boolean;
  surModifier: (patch: ModificationLigne) => void;
  surRetirer: () => void;
  surReessayer: () => void;
}) {
  const id = useId();
  const { fichier, touches } = ligne;
  const verrou = estVerrouillee(ligne);
  const enEnvoi = ligne.etat === "envoi";

  // « Réveil du serveur… » : envoi terminé côté navigateur mais aucune réponse après 8 s. L'envoi n'est
  // jamais rejoué automatiquement ; si le serveur échoue, la ligne propose « Réessayer ».
  const [reveil, setReveil] = useState(false);
  const attendReponse = enEnvoi && ligne.progression >= 100;
  useEffect(() => {
    if (!attendReponse) return;
    const minuteur = setTimeout(() => setReveil(true), DELAI_REVEIL_MS);
    return () => {
      clearTimeout(minuteur);
      setReveil(false);
    };
  }, [attendReponse]);

  const matiereAffichee = ligne.matiere === MATIERE_NOUVELLE ? ligne.nouvelleMatiere : ligne.matiere;
  const erreurNom = touches.nom && ligne.nom.trim() === "" ? TEXTES_DOCUMENTS.nomRequis : null;
  const erreurMatiere =
    touches.matiere && ligne.matiere === ""
      ? TEXTES_DOCUMENTS.matiereRequise
      : touches.nouvelleMatiere && ligne.matiere === MATIERE_NOUVELLE && matiereAffichee.trim() === ""
        ? TEXTES_DOCUMENTS.nouvelleMatiereRequise
        : null;
  const erreurCategorie = touches.categorie && ligne.categorie === "" ? TEXTES_DOCUMENTS.categorieRequise : null;

  const erreur = erreurLocale ?? ligne.erreur;
  const relancable = !erreurLocale && ligne.etat === "erreur" && estRelancable(ligne.erreur);

  return (
    <li className="rounded-lg border border-border bg-surface-raised p-4 min-[821px]:p-6">
      <div role="group" aria-label={fichier.name} data-cle={ligne.cle} tabIndex={-1} className="flex flex-col gap-4 outline-none">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="min-w-0 break-words">
            <span className="label text-ink">{fichier.name}</span>
            <span className="meta text-ink-muted"> · {formaterTaille(fichier.size)}</span>
          </p>
          <Button
            variant="ghost"
            disabled={actionsBloquees || ligne.etat === "file" || enEnvoi}
            aria-label={TEXTES_IMPORT_LOT.retirerFichier(fichier.name)}
            onClick={surRetirer}
          >
            {TEXTES_IMPORT_LOT.retirer}
          </Button>
        </div>

        {erreur && (
          <div role="alert" className="body flex flex-wrap items-center gap-2 text-ink">
            <CircleAlert aria-hidden="true" className="size-4 shrink-0 text-danger" />
            <span>{texteErreurLigne(erreur)}</span>
            {!erreurLocale && erreur.code === "DOUBLON" && estUuid(erreur.documentId) && (
              <Link
                href={`/admin/documents/${erreur.documentId}`}
                className="inline-flex min-h-touch items-center text-accent-ink underline underline-offset-2 outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
              >
                {TEXTES_DOCUMENTS.voirExistant}
              </Link>
            )}
            {relancable && (
              <Button
                variant="secondary"
                disabled={actionsBloquees}
                aria-label={TEXTES_IMPORT_LOT.reessayerFichier(fichier.name)}
                onClick={surReessayer}
              >
                {TEXTES_DOCUMENTS.reessayer}
              </Button>
            )}
          </div>
        )}

        <fieldset disabled={verrou} className="flex min-w-0 flex-col gap-4">
          <div className="flex flex-col gap-1.5">
            <label htmlFor={`${id}-nom`} className="label text-ink">
              {TEXTES_DOCUMENTS.nom}
            </label>
            <input
              id={`${id}-nom`}
              type="text"
              value={ligne.nom}
              maxLength={LONGUEUR_MAX_NOM}
              required
              aria-required="true"
              aria-invalid={erreurNom ? true : undefined}
              aria-describedby={erreurNom ? `${id}-erreur-nom` : undefined}
              onChange={(e) => surModifier({ nom: e.target.value, nomModifie: e.target.value !== "" })}
              onBlur={() => surModifier({ toucher: "nom" })}
              className={CHAMP}
            />
            {erreurNom && <MessageChamp id={`${id}-erreur-nom`}>{erreurNom}</MessageChamp>}
          </div>

          <div className="flex flex-col gap-1.5">
            <label htmlFor={`${id}-matiere`} className="label text-ink">
              {TEXTES_DOCUMENTS.matiere}
            </label>
            <select
              id={`${id}-matiere`}
              value={ligne.matiere}
              required
              aria-required="true"
              aria-invalid={erreurMatiere && ligne.matiere === "" ? true : undefined}
              aria-describedby={`${id}-erreur-matiere`}
              onChange={(e) => surModifier({ matiere: e.target.value })}
              onBlur={() => surModifier({ toucher: "matiere" })}
              className={CHAMP}
            >
              <option value="">{TEXTES_DOCUMENTS.matiereVide}</option>
              {matieres.map((m) => (
                <option key={m.id} value={m.nom}>
                  {m.nom}
                </option>
              ))}
              <option value={MATIERE_NOUVELLE}>{TEXTES_DOCUMENTS.creerMatiere}</option>
            </select>
            {ligne.matiere === MATIERE_NOUVELLE && (
              <>
                <label htmlFor={`${id}-nouvelle-matiere`} className="label text-ink">
                  {TEXTES_DOCUMENTS.nouvelleMatiere}
                </label>
                <input
                  id={`${id}-nouvelle-matiere`}
                  type="text"
                  value={ligne.nouvelleMatiere}
                  maxLength={LONGUEUR_MAX_MATIERE}
                  required
                  aria-required="true"
                  aria-invalid={erreurMatiere && ligne.nouvelleMatiere.trim() === "" ? true : undefined}
                  aria-describedby={`${id}-erreur-matiere`}
                  onChange={(e) => surModifier({ nouvelleMatiere: e.target.value })}
                  onBlur={() => surModifier({ toucher: "nouvelleMatiere" })}
                  className={CHAMP}
                />
              </>
            )}
            <div id={`${id}-erreur-matiere`}>
              {erreurMatiere && <MessageChamp id={`${id}-erreur-matiere-texte`}>{erreurMatiere}</MessageChamp>}
              {matieresEchec && <p className="meta text-ink-muted">{TEXTES_DOCUMENTS.matieresIndisponibles}</p>}
            </div>
          </div>

          <div className="flex flex-col gap-1.5">
            <label htmlFor={`${id}-categorie`} className="label text-ink">
              {TEXTES_DOCUMENTS.categorie}
            </label>
            <select
              id={`${id}-categorie`}
              value={ligne.categorie}
              required
              aria-required="true"
              aria-invalid={erreurCategorie ? true : undefined}
              aria-describedby={erreurCategorie ? `${id}-erreur-categorie` : undefined}
              onChange={(e) => surModifier({ categorie: e.target.value })}
              onBlur={() => surModifier({ toucher: "categorie" })}
              className={CHAMP}
            >
              <option value="">{TEXTES_DOCUMENTS.categorieVide}</option>
              {CATEGORIES.map((c) => (
                <option key={c} value={c}>
                  {TEXTES_DOCUMENTS.categories[c]}
                </option>
              ))}
            </select>
            {erreurCategorie && <MessageChamp id={`${id}-erreur-categorie`}>{erreurCategorie}</MessageChamp>}
          </div>

          <div className="flex flex-col gap-1.5">
            <label htmlFor={`${id}-description`} className="label text-ink">
              {TEXTES_DOCUMENTS.description}
            </label>
            <textarea
              id={`${id}-description`}
              value={ligne.description}
              maxLength={LONGUEUR_MAX_DESCRIPTION}
              rows={3}
              aria-describedby={`${id}-compteur`}
              onChange={(e) => surModifier({ description: e.target.value })}
              className={cn(CHAMP, "min-h-22 resize-y")}
            />
            <p id={`${id}-compteur`} className="meta text-ink-muted">
              {TEXTES_DOCUMENTS.compteur(ligne.description.length, LONGUEUR_MAX_DESCRIPTION)}
            </p>
          </div>
        </fieldset>

        {ligne.etat === "file" && <p className="meta text-ink-muted">{TEXTES_IMPORT_LOT.enAttente}</p>}
        {enEnvoi && (
          <div className="flex flex-col gap-1.5">
            <BarreProgression
              valeur={ligne.progression}
              libelle={TEXTES_IMPORT_LOT.envoiProgression(fichier.name, ligne.progression)}
            />
            <p className="meta text-ink-muted">
              {TEXTES_IMPORT_LOT.envoiProgression(fichier.name, ligne.progression)}
              {reveil && ` ${TEXTES_REVEIL.titre}`}
            </p>
          </div>
        )}
        {ligne.etat === "importe" && (
          <p className="label flex items-center gap-2 text-ink">
            <Check aria-hidden="true" className="size-4 shrink-0 text-success [stroke-width:1.75]" />
            {TEXTES_IMPORT_LOT.importe}
          </p>
        )}
      </div>
    </li>
  );
}
