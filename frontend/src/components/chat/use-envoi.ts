"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { abonnerEnvoi, acquitterEchec, lireEtatEnvoi, type EtatEnvoi } from "@/lib/sessions/envoi";

const ETAT_SERVEUR: EtatEnvoi = { sessionId: null, envois: [], echec: null, sessionEnAttente: null, sessionNeuve: null, reveil: false, limite: null, confirmationPii: null };

/** État de l'envoi en cours (store partagé entre l'Accueil et la page de Session). */
export function useEtatEnvoi(): EtatEnvoi {
  return useSyncExternalStore(abonnerEnvoi, lireEtatEnvoi, () => ETAT_SERVEUR);
}

/**
 * Reprend un échec survenu AVANT le flux : la question est remise dans le compositeur (telle quelle ; si
 * l'Étudiant a déjà retapé quelque chose, elle est placée avant sa nouvelle saisie), et le code de l'échec
 * est exposé pour l'afficher. `sessionId` nul : l'Accueil (Session créée mais question non acceptée).
 * `occupe` : un envoi est en cours de remise au compositeur (la restitution attend la fin). `effacerEchec` est à appeler dès que l'Étudiant modifie sa saisie.
 */
export function useEchecEnvoi(
  sessionId: string | null,
  texte: string,
  changer: (valeur: string) => void,
  occupe: boolean,
): { codeEchec: string | null; effacerEchec: () => void } {
  const etat = useEtatEnvoi();
  const [repris, setRepris] = useState<{ cle: number; code: string } | null>(null);
  const [ignoree, setIgnoree] = useState<number | null>(null);
  const texteCourant = useRef(texte);
  const changerCourant = useRef(changer);
  useEffect(() => {
    texteCourant.current = texte;
    changerCourant.current = changer;
  });

  const echec = etat.echec && etat.echec.sessionId === (sessionId ?? etat.sessionEnAttente) ? etat.echec : null;
  const cle = echec ? echec.cle : null;
  const question = echec ? echec.question : "";

  // Le code est retenu pendant le rendu (état dérivé du store), puis l'effet remet la question en place.
  if (echec && repris?.cle !== echec.cle && ignoree !== echec.cle) setRepris({ cle: echec.cle, code: echec.code });

  useEffect(() => {
    // Pas pendant la poignée de main d'envoi : le compositeur vide encore son champ après un succès ;
    // la question est remise ensuite, sans être effacée ni dupliquée.
    if (cle === null || occupe) return;
    const saisie = texteCourant.current;
    changerCourant.current(saisie.trim() === "" ? question : `${question}\n${saisie}`);
    // Dans une Session, l'échec est repris : la Session n'est plus « en attente » pour l'Accueil.
    acquitterEchec(cle, sessionId !== null);
  }, [cle, question, sessionId, occupe]);

  // Après une modification de la saisie, un même échec n'est jamais réaffiché.
  const effacerEchec = useCallback(() => {
    if (repris) setIgnoree(repris.cle);
    setRepris(null);
  }, [repris]);
  // La confirmation de données personnelles (story 5.4) a son dialogue : aucun message d'erreur n'est affiché pour ce code.
  return { codeEchec: repris && repris.code !== "PII_CONFIRMATION_REQUISE" ? repris.code : null, effacerEchec };
}
