"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { VueAccueil } from "@/components/chat/vue-accueil";
import { accueilDemonte, envoyerDepuisAccueil } from "@/lib/sessions/envoi";

// Accueil branché sur l'envoi réel (story 3.5) : crée la Session, lance le flux dans le store partagé puis
// navigue vers `/session/{id}` sans recharger (`router.push`) ; la page de Session adopte le flux. Un échec
// de création (aucune navigation) conserve la saisie et affiche le message du code.
export function AccueilConnecte() {
  const router = useRouter();
  const monte = useRef(false);
  const [codeErreur, setCodeErreur] = useState<string | null>(null);

  useEffect(() => {
    monte.current = true;
    return () => {
      monte.current = false;
      // Navigation interrompue (autre lien, retour) : le flux non adopté sera abandonné.
      accueilDemonte();
    };
  }, []);

  const surEnvoyer = useCallback(
    async (question: string) => {
      setCodeErreur(null);
      const r = await envoyerDepuisAccueil(
        question,
        (chemin) => router.push(chemin),
        () => monte.current,
      );
      if (!r.ok && monte.current) setCodeErreur(r.code);
      return r.ok;
    },
    [router],
  );

  return <VueAccueil surEnvoyer={surEnvoyer} codeErreur={codeErreur} surModification={() => setCodeErreur(null)} />;
}
