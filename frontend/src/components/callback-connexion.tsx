"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { AccesRefuse } from "@/components/acces-refuse";
import { traiterRetourGithub, type ResultatCallback } from "@/lib/auth/callback";
import { poserMessageConnexion } from "@/lib/auth/message-connexion";
import { TEXTES_CONNEXION } from "@/lib/messages";

// Le code d'autorisation n'est échangé qu'une fois, même si l'effet est rejoué (mode strict).
let traitement: { cle: string; promesse: Promise<ResultatCallback> } | null = null;

function lancerTraitement(recherche: string): Promise<ResultatCallback> {
  if (traitement?.cle !== recherche) {
    traitement = { cle: recherche, promesse: traiterRetourGithub(new URLSearchParams(recherche)) };
  }
  return traitement.promesse;
}

export function CallbackConnexion() {
  const router = useRouter();
  const [desactive, setDesactive] = useState(false);

  useEffect(() => {
    let annule = false;
    const recherche = window.location.search;
    void lancerTraitement(recherche).then((resultat) => {
      if (annule) return;
      // L'URL de retour (code d'autorisation) ne reste pas dans l'historique.
      if (resultat.type === "connecte") router.replace(resultat.destination);
      else if (resultat.type === "desactive") setDesactive(true);
      else {
        poserMessageConnexion(resultat.message);
        router.replace("/");
      }
    });
    return () => {
      annule = true;
    };
  }, [router]);

  if (desactive) return <AccesRefuse variante="desactive" />;
  return (
    <main className="flex min-h-dvh items-center justify-center bg-bg p-4">
      <p role="status" className="body text-ink-muted">
        {TEXTES_CONNEXION.traitement}
      </p>
    </main>
  );
}
