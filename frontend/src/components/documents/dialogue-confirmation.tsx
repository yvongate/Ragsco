"use client";

import { useEffect, useId, useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import { TriangleAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import { usePiegeFocus } from "@/components/coquille/focus";
import { TEXTES_DOCUMENTS } from "@/lib/messages";

// Dialogue de confirmation accessible (réindexation, autorisation ou retrait d'un passage, renommage
// de Matière) : `role="alertdialog"`, focus piégé, Échap ferme, focus initial sur « Annuler » (premier
// élément focalisable), action à droite, focus rendu au déclencheur. Sur mobile, feuille du bas.
// Rendu sous `document.body` (portail) : le dialogue échappe aux contextes d'empilement des cellules
// (`relative z-10`) et couvre l'en-tête collant. Aucun style en ligne ni bibliothèque de fenêtres
// flottantes (CSP sans `unsafe-inline`).
export function DialogueConfirmation({
  titre,
  texte,
  libelleAction,
  libelleAnnuler = TEXTES_DOCUMENTS.annuler,
  destructive = false,
  occupe = false,
  erreur,
  iconeErreur = false,
  fermerSurVoile = false,
  confirmationParSaisie,
  declencheur,
  surConfirmer,
  surAnnuler,
}: {
  titre: string;
  texte: string;
  libelleAction: string;
  /** Libellé du premier bouton (focus par défaut) : « Annuler » sauf indication contraire (« Modifier », story 5.4). */
  libelleAnnuler?: string;
  destructive?: boolean;
  occupe?: boolean;
  erreur?: string | null;
  /** Message d'erreur précédé d'une icône d'avertissement (sans rouge) : suppression de session et d'historique. */
  iconeErreur?: boolean;
  /** Un clic sur le voile ferme le dialogue (sauf pendant la requête). */
  fermerSurVoile?: boolean;
  /** Confirmation renforcée (suppression de compte, story 8.1) : le bouton d'action reste inactif tant que `mot` n'est pas saisi. */
  confirmationParSaisie?: { libelle: string; mot: string };
  /** Élément qui reprend le focus à la fermeture ; absent : l'appelant place lui-même le focus (dialogue sans déclencheur propre). */
  declencheur?: RefObject<HTMLElement | null>;
  surConfirmer: () => void;
  surAnnuler: () => void;
}) {
  const id = useId();
  const zone = useRef<HTMLDivElement>(null);
  const messageErreur = useRef<HTMLParagraphElement>(null);
  const sansDeclencheur = useRef<HTMLElement | null>(null);
  const boutonAnnuler = useRef<HTMLButtonElement>(null);
  const [saisie, setSaisie] = useState("");
  const saisieValide = !confirmationParSaisie || saisie.trim() === confirmationParSaisie.mot;
  // Après un échec, le focus va au message (les boutons étaient désactivés pendant la requête).
  useEffect(() => {
    if (erreur) messageErreur.current?.focus();
  }, [erreur]);
  // Échap ne ferme pas pendant la requête : la décision est déjà partie.
  usePiegeFocus(true, zone, declencheur ?? sansDeclencheur, () => {
    if (!occupe) surAnnuler();
  });
  // Avec un champ de saisie avant les boutons, le focus initial reste sur « Annuler » (action prudente par défaut).
  useEffect(() => {
    if (confirmationParSaisie) boutonAnnuler.current?.focus();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- à l'ouverture seulement
  }, []);

  return createPortal(
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-ink/40 p-0 min-[821px]:items-center min-[821px]:p-4"
      onClick={(e) => {
        if (fermerSurVoile && !occupe && e.target === e.currentTarget) surAnnuler();
      }}
    >
      <div
        ref={zone}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={`${id}-titre`}
        aria-describedby={`${id}-texte`}
        className="flex max-h-full w-full max-w-md flex-col gap-4 overflow-y-auto rounded-t-lg border border-border bg-surface-raised p-6 shadow-elev-2 min-[821px]:rounded-lg"
      >
        <h2 id={`${id}-titre`} className="title text-ink">
          {titre}
        </h2>
        <p id={`${id}-texte`} className="body text-ink">
          {texte}
        </p>
        {confirmationParSaisie && (
          <div className="flex flex-col gap-2">
            <label htmlFor={`${id}-saisie`} className="body text-ink">
              {confirmationParSaisie.libelle}
            </label>
            <input
              id={`${id}-saisie`}
              type="text"
              value={saisie}
              disabled={occupe}
              autoComplete="off"
              autoCapitalize="off"
              autoCorrect="off"
              spellCheck={false}
              onChange={(e) => setSaisie(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && saisieValide && !occupe) {
                  e.preventDefault();
                  surConfirmer();
                }
              }}
              className="min-h-touch w-full rounded-md border border-border-strong bg-surface px-3 body text-ink outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
            />
          </div>
        )}
        {erreur && (
          <p
            ref={messageErreur}
            tabIndex={-1}
            role="alert"
            className={iconeErreur ? "body flex items-start gap-2 text-ink outline-none" : "body text-ink outline-none"}
          >
            {iconeErreur ? (
              <>
                <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-warning" />
                <span>{erreur}</span>
              </>
            ) : (
              erreur
            )}
          </p>
        )}
        <div className="flex flex-wrap justify-end gap-3">
          <Button ref={boutonAnnuler} type="button" variant="secondary" disabled={occupe} onClick={surAnnuler}>
            {libelleAnnuler}
          </Button>
          <Button
            type="button"
            variant={destructive ? "danger" : "primary"}
            disabled={occupe || !saisieValide}
            aria-busy={occupe || undefined}
            onClick={surConfirmer}
          >
            {libelleAction}
          </Button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
