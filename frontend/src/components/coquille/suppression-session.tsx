"use client";

import { useRef, useState, type RefObject } from "react";
import { useRouter } from "next/navigation";
import { DialogueConfirmation } from "@/components/documents/dialogue-confirmation";
import { TEXTES_LISTE_SESSIONS } from "@/lib/messages";
import { appliquerSuppressionSession, supprimerSession } from "@/lib/sessions/suppression";

/**
 * Dialogue « Supprimer cette session ? » (story 4.7) : focus initial sur « Annuler », Échap et voile ferment sans rien
 * supprimer, focus rendu au bouton « … ». Pendant la requête « Supprimer » est occupé (double clic sans effet). Après le
 * succès, si c'est la session ouverte, navigation vers l'Accueil (remplacement d'historique) et `surSupprimee` (tiroir mobile
 * fermé) ; en cas d'échec le dialogue reste ouvert avec le message et « Supprimer » redevient actif.
 */
export function DialogueSuppressionSession({
  sessionId,
  active,
  declencheur,
  surFermer,
  surSupprimee,
}: {
  sessionId: string;
  active: boolean;
  declencheur: RefObject<HTMLElement | null>;
  surFermer: () => void;
  surSupprimee?: () => void;
}) {
  const router = useRouter();
  const verrou = useRef(false);
  const [occupe, setOccupe] = useState(false);
  const [erreur, setErreur] = useState<string | null>(null);

  const confirmer = async () => {
    if (verrou.current) return;
    verrou.current = true;
    setOccupe(true);
    setErreur(null);
    const resultat = await supprimerSession(sessionId);
    if (resultat.ok) {
      if (active) {
        router.replace("/accueil");
        surSupprimee?.();
      }
      surFermer();
      appliquerSuppressionSession(sessionId);
      return;
    }
    verrou.current = false;
    setOccupe(false);
    if (resultat.raison === "echec") setErreur(TEXTES_LISTE_SESSIONS.supprimerEchec);
  };

  return (
    <DialogueConfirmation
      titre={TEXTES_LISTE_SESSIONS.supprimerTitre}
      texte={TEXTES_LISTE_SESSIONS.supprimerTexte}
      libelleAction={TEXTES_LISTE_SESSIONS.supprimer}
      destructive
      occupe={occupe}
      erreur={erreur}
      iconeErreur
      fermerSurVoile
      declencheur={declencheur}
      surConfirmer={() => void confirmer()}
      surAnnuler={surFermer}
    />
  );
}
