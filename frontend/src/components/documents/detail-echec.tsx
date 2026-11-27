"use client";

import { useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import type { DocumentListe } from "@/lib/documents/api";
import { TEXTES_DOCUMENTS, messagePourEchec, messagePourRelance } from "@/lib/messages";
import type { ResultatRelance } from "./use-liste-documents";

export type Relancer = (id: string) => Promise<ResultatRelance>;

// Panneau d'un Document en échec : message lu par `code_erreur` (jamais le texte du serveur) et
// « Relancer l'indexation ». Occupé pendant la requête ; un second clic ne relance pas une seconde fois.
export function DetailEchec({
  document,
  identifiant,
  relancer,
  surRefus,
}: {
  document: DocumentListe;
  identifiant: string;
  relancer: Relancer;
  /** Annonce complémentaire d'un refus de relance (la ligne peut disparaître à l'actualisation). */
  surRefus?: (message: string) => void;
}) {
  const [occupe, setOccupe] = useState(false);
  const [erreur, setErreur] = useState<string | null>(null);
  const verrou = useRef(false);

  const lancer = async () => {
    if (verrou.current) return;
    verrou.current = true;
    setOccupe(true);
    setErreur(null);
    try {
      const resultat = await relancer(document.id);
      if (!resultat.ok) {
        const message = messagePourRelance(resultat.code);
        setErreur(message);
        if (resultat.code === "INDEXATION_NON_RELANCABLE" || resultat.code === "DOCUMENT_INTROUVABLE") {
          surRefus?.(message);
        }
      }
    } finally {
      verrou.current = false;
      setOccupe(false);
    }
  };

  return (
    <div id={identifiant} className="flex flex-col items-start gap-3 rounded-md bg-surface px-4 py-3">
      <p className="body text-ink">{messagePourEchec(document.code_erreur)}</p>
      {erreur && (
        <p role="alert" className="body text-ink">
          {erreur}
        </p>
      )}
      <Button
        variant="secondary"
        aria-label={`${TEXTES_DOCUMENTS.relancer} : ${document.nom}`}
        aria-busy={occupe || undefined}
        disabled={occupe}
        onClick={() => void lancer()}
      >
        {TEXTES_DOCUMENTS.relancer}
      </Button>
    </div>
  );
}
