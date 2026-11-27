"use client";

import { useRef, useState } from "react";
import { Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DialogueConfirmation } from "@/components/documents/dialogue-confirmation";
import { TEXTES_PARAMETRES } from "@/lib/messages";
import { appliquerSuppressionHistorique, supprimerHistorique } from "@/lib/sessions/suppression";

/**
 * Section « Historique » de la page Paramètres (Étudiant, story 4.8) : bouton « Supprimer tout l'historique » et dialogue de
 * confirmation (focus initial sur « Annuler », Échap et voile ferment sans rien supprimer, focus rendu au bouton). La page
 * n'affiche ni nombre de sessions ni titre. L'Étudiant reste sur la page après le succès.
 */
export function SuppressionHistorique() {
  const bouton = useRef<HTMLButtonElement>(null);
  const verrou = useRef(false);
  const [ouvert, setOuvert] = useState(false);
  const [occupe, setOccupe] = useState(false);
  const [erreur, setErreur] = useState<string | null>(null);

  const confirmer = async () => {
    if (verrou.current) return;
    verrou.current = true;
    setOccupe(true);
    setErreur(null);
    const resultat = await supprimerHistorique();
    verrou.current = false;
    setOccupe(false);
    if (resultat.ok) {
      setOuvert(false);
      appliquerSuppressionHistorique();
    } else if (resultat.raison === "echec") {
      setErreur(TEXTES_PARAMETRES.historiqueEchec);
    }
  };

  return (
    <section aria-labelledby="titre-historique" className="flex flex-col gap-3">
      <h2 id="titre-historique" className="title text-ink">
        {TEXTES_PARAMETRES.historiqueTitre}
      </h2>
      <p className="body text-ink-muted">{TEXTES_PARAMETRES.historiqueAide}</p>
      <div>
        <Button
          ref={bouton}
          variant="secondary"
          onClick={() => {
            setErreur(null);
            setOuvert(true);
          }}
          className="text-danger"
        >
          <Trash2 aria-hidden="true" className="size-4 shrink-0" />
          {TEXTES_PARAMETRES.historiqueBouton}
        </Button>
      </div>
      {ouvert && (
        <DialogueConfirmation
          titre={TEXTES_PARAMETRES.historiqueDialogueTitre}
          texte={TEXTES_PARAMETRES.historiqueDialogueTexte}
          libelleAction={TEXTES_PARAMETRES.historiqueConfirmer}
          destructive
          occupe={occupe}
          erreur={erreur}
          iconeErreur
          fermerSurVoile
          declencheur={bouton}
          surConfirmer={() => void confirmer()}
          surAnnuler={() => setOuvert(false)}
        />
      )}
    </section>
  );
}
