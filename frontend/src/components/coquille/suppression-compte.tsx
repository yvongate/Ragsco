"use client";

import { useRef, useState } from "react";
import { UserX } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DialogueConfirmation } from "@/components/documents/dialogue-confirmation";
import { MESSAGES_ERREURS, TEXTES_PARAMETRES } from "@/lib/messages";
import { supprimerCompte, terminerSuppressionCompte } from "@/lib/auth/suppression-compte";

/**
 * Section « Compte » de la page Paramètres (Étudiant seulement, story 8.1), distincte de « Historique » : bouton « Supprimer mon
 * compte » (style destructif discret) et dialogue de confirmation renforcée (focus initial sur « Annuler », Échap et voile ferment
 * sans rien supprimer, saisie du mot SUPPRIMER obligatoire pour activer l'action). Au succès, le client se déconnecte localement,
 * efface ses données locales et affiche la page de connexion ; en cas d'échec il reste dans le dialogue, sans perte d'accès.
 */
export function SuppressionCompte() {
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
    const resultat = await supprimerCompte();
    if (resultat.ok) {
      // Le verrou reste posé : aucune seconde suppression pendant le retour à la page de connexion.
      await terminerSuppressionCompte();
      return;
    }
    verrou.current = false;
    setOccupe(false);
    if (resultat.raison === "admin") setErreur(MESSAGES_ERREURS.ADMIN_NON_SUPPRIMABLE);
    else if (resultat.raison === "echec") setErreur(TEXTES_PARAMETRES.compteEchec);
  };

  return (
    <section aria-labelledby="titre-compte" className="flex flex-col gap-3">
      <h2 id="titre-compte" className="title text-ink">
        {TEXTES_PARAMETRES.compteTitre}
      </h2>
      <p className="body text-ink-muted">{TEXTES_PARAMETRES.compteAide}</p>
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
          <UserX aria-hidden="true" className="size-4 shrink-0" />
          {TEXTES_PARAMETRES.compteBouton}
        </Button>
      </div>
      {ouvert && (
        <DialogueConfirmation
          titre={TEXTES_PARAMETRES.compteDialogueTitre}
          texte={TEXTES_PARAMETRES.compteDialogueTexte}
          libelleAction={TEXTES_PARAMETRES.compteConfirmer}
          destructive
          occupe={occupe}
          erreur={erreur}
          iconeErreur
          fermerSurVoile
          confirmationParSaisie={{ libelle: TEXTES_PARAMETRES.compteSaisie, mot: TEXTES_PARAMETRES.compteMot }}
          declencheur={bouton}
          surConfirmer={() => void confirmer()}
          surAnnuler={() => setOuvert(false)}
        />
      )}
    </section>
  );
}
