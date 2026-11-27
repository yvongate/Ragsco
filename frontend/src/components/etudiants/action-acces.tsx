"use client";

import { useId, useRef, useState } from "react";
import { DialogueConfirmation } from "@/components/documents/dialogue-confirmation";
import { ErreurApi } from "@/lib/api/client";
import { changerAcces, type CompteEtudiant } from "@/lib/etudiants/api";
import { TEXTES_ETUDIANTS, messagePourAcces } from "@/lib/messages";
import { cn } from "@/lib/utils";

// Colonne « Accès » (story 6.3) : interrupteur (`role="switch"`, cible de 44 px, nom accessible « Accès du compte <adresse> »)
// et dialogue de confirmation (centré sur ordinateur, feuille du bas sous 821 px, focus sur « Annuler », Échap ferme, focus rendu
// à l'interrupteur). Sur la ligne de l'Administrateur l'interrupteur est désactivé (`aria-disabled`, reste focalisable) avec un
// texte visible et une infobulle accessible. Un double clic ne produit qu'une requête (verrou). Un échec laisse la ligne
// inchangée : le message reste dans le dialogue, l'action peut être relancée.
export function ActionAcces({
  compte,
  surMisAJour,
}: {
  compte: CompteEtudiant;
  surMisAJour: (compte: CompteEtudiant, actif: boolean) => void;
}) {
  const declencheur = useRef<HTMLButtonElement>(null);
  const verrou = useRef(false);
  const identifiantAide = useId();
  const [cible, setCible] = useState<boolean | null>(null); // état demandé tant que le dialogue est ouvert
  const [occupe, setOccupe] = useState(false);
  const [erreur, setErreur] = useState<string | null>(null);
  const nom = TEXTES_ETUDIANTS.accesNom(compte.email);

  const confirmer = async () => {
    if (verrou.current || cible === null) return;
    verrou.current = true;
    setOccupe(true);
    setErreur(null);
    try {
      const misAJour = await changerAcces(compte.id, cible);
      const actif = cible;
      setCible(null);
      surMisAJour(misAJour, actif);
    } catch (e) {
      setErreur(messagePourAcces(e instanceof ErreurApi ? e.code : "ERREUR_INCONNUE"));
    } finally {
      verrou.current = false;
      setOccupe(false);
    }
  };

  if (compte.est_administrateur) {
    return (
      <div className="flex flex-wrap items-center justify-end gap-2">
        <span className="meta text-ink-muted">{TEXTES_ETUDIANTS.adminNonDesactivable}</span>
        <Interrupteur actif={compte.actif} nom={nom} desactive aide={identifiantAide} declencheur={declencheur} />
        <span id={identifiantAide} className="sr-only">
          {TEXTES_ETUDIANTS.adminInfobulle}
        </span>
      </div>
    );
  }

  const desactivation = cible === false;
  return (
    <>
      <Interrupteur
        actif={compte.actif}
        nom={nom}
        declencheur={declencheur}
        surActivation={() => {
          setErreur(null);
          setCible(!compte.actif);
        }}
      />
      {cible !== null && (
        <DialogueConfirmation
          titre={desactivation ? TEXTES_ETUDIANTS.desactiverTitre : TEXTES_ETUDIANTS.reactiverTitre}
          texte={desactivation ? TEXTES_ETUDIANTS.desactiverTexte : TEXTES_ETUDIANTS.reactiverTexte}
          libelleAction={desactivation ? TEXTES_ETUDIANTS.desactiverAction : TEXTES_ETUDIANTS.reactiverAction}
          destructive={desactivation}
          occupe={occupe}
          erreur={erreur}
          declencheur={declencheur}
          surConfirmer={() => void confirmer()}
          surAnnuler={() => setCible(null)}
        />
      )}
    </>
  );
}

function Interrupteur({
  actif,
  nom,
  desactive = false,
  aide,
  declencheur,
  surActivation,
}: {
  actif: boolean;
  nom: string;
  desactive?: boolean;
  aide?: string;
  declencheur: React.RefObject<HTMLButtonElement | null>;
  surActivation?: () => void;
}) {
  return (
    <button
      ref={declencheur}
      type="button"
      role="switch"
      aria-checked={actif}
      aria-label={nom}
      aria-disabled={desactive || undefined}
      aria-describedby={aide}
      title={desactive ? TEXTES_ETUDIANTS.adminInfobulle : undefined}
      aria-haspopup={desactive ? undefined : "dialog"}
      onClick={desactive ? undefined : surActivation}
      className={cn(
        "flex size-touch shrink-0 items-center justify-center rounded-md outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring",
        desactive && "cursor-not-allowed opacity-60",
      )}
    >
      <span
        aria-hidden="true"
        className={cn(
          "relative inline-flex h-6 w-11 items-center rounded-full border border-border-strong transition-colors",
          actif ? "bg-accent-vis" : "bg-surface",
        )}
      >
        <span
          className={cn(
            "inline-block size-4 rounded-full transition-transform",
            actif ? "translate-x-6 bg-surface-raised" : "translate-x-1 bg-ink-muted",
          )}
        />
      </span>
    </button>
  );
}
