"use client";

import { useRef, useState } from "react";
import { Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ErreurApi } from "@/lib/api/client";
import { supprimerDocument } from "@/lib/documents/api";
import { TEXTES_SUPPRESSION, messagePourSuppression } from "@/lib/messages";
import { DialogueConfirmation } from "./dialogue-confirmation";

// Action « Supprimer » d'un Document, disponible quel que soit son statut : bouton déclencheur et
// dialogue de confirmation (centré sur grand écran, feuille du bas sur mobile ; focus initial sur
// « Annuler », Échap ferme sans effet). `compact` : variante de ligne de liste (icône seule à partir de
// 821 px, nom accessible complet avec le nom du Document). Après `204` (ou `404`, le Document n'existe
// plus), `surSupprime` retire la ligne ou quitte le détail ; toute autre erreur reste dans le dialogue,
// avec un message choisi par code.
export function ActionSupprimer({
  id,
  nom,
  compact = false,
  surSupprime,
  surDemande,
}: {
  id: string;
  nom: string;
  compact?: boolean;
  surSupprime: (resultat: { introuvable: boolean }) => void;
  /** Vrai dès que la suppression est lancée (l'appelant suspend son interrogation), faux si elle échoue. */
  surDemande?: (enCours: boolean) => void;
}) {
  const declencheur = useRef<HTMLButtonElement>(null);
  const verrou = useRef(false);
  const [ouvert, setOuvert] = useState(false);
  const [occupe, setOccupe] = useState(false);
  const [erreur, setErreur] = useState<string | null>(null);
  // Après un `204` (ou un `404`) : l'action est désactivée, aucun second `DELETE` ni second retour.
  const [supprime, setSupprime] = useState(false);

  const confirmer = async () => {
    if (verrou.current || supprime) return;
    verrou.current = true;
    setOccupe(true);
    setErreur(null);
    surDemande?.(true);
    try {
      await supprimerDocument(id);
      setSupprime(true);
      setOuvert(false);
      surSupprime({ introuvable: false });
    } catch (e) {
      const code = e instanceof ErreurApi ? e.code : "ERREUR_INCONNUE";
      if (code === "DOCUMENT_INTROUVABLE") {
        setSupprime(true);
        setOuvert(false);
        surSupprime({ introuvable: true });
      } else {
        surDemande?.(false);
        setErreur(messagePourSuppression(code));
      }
    } finally {
      verrou.current = false;
      setOccupe(false);
    }
  };

  return (
    <>
      <Button
        ref={declencheur}
        variant={compact ? "ghost" : "secondary"}
        aria-haspopup="dialog"
        disabled={supprime}
        aria-label={compact ? TEXTES_SUPPRESSION.actionPour(nom) : undefined}
        onClick={() => {
          setErreur(null);
          setOuvert(true);
        }}
        className={compact ? "text-ink" : undefined}
      >
        <Trash2 aria-hidden="true" />
        <span className={compact ? "min-[821px]:sr-only" : undefined}>{TEXTES_SUPPRESSION.action}</span>
      </Button>
      {ouvert && (
        <DialogueConfirmation
          titre={TEXTES_SUPPRESSION.dialogueTitre}
          texte={TEXTES_SUPPRESSION.dialogueTexte}
          libelleAction={TEXTES_SUPPRESSION.dialogueAction}
          destructive
          occupe={occupe}
          erreur={erreur}
          declencheur={declencheur}
          surConfirmer={() => void confirmer()}
          surAnnuler={() => setOuvert(false)}
        />
      )}
    </>
  );
}
