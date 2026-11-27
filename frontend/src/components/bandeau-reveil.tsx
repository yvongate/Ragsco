"use client";

import { useSyncExternalStore } from "react";
import { Loader } from "lucide-react";
import { Button } from "@/components/ui/button";
import { abonnerEtatAttente, lireEtatAttente, relancerRequetes } from "@/lib/api/client";
import { messagePourCode, TEXTES_REVEIL } from "@/lib/messages";

// Bandeau calme (fond surface, texte atténué) : jamais de couleur d'erreur.
export function BandeauReveil() {
  const etat = useSyncExternalStore(abonnerEtatAttente, lireEtatAttente, () => "repos" as const);

  // Région role="status" permanente (vide au repos) : le contenu y apparaît et est annoncé.
  return (
    <div className="pointer-events-none fixed inset-x-0 top-0 z-50 p-4">
      <div role="status" className="mx-auto max-w-reading">
        {etat !== "repos" && (
          <div className="pointer-events-auto flex items-center gap-3 rounded-md border border-border bg-surface p-3 text-ink-muted body">
            <Loader aria-hidden="true" className={etat === "reveil" ? "size-5 shrink-0 pulse-lent" : "size-5 shrink-0"} />
            {etat === "reveil" ? (
              <p>
                <span className="label block">{TEXTES_REVEIL.titre}</span>
                <span className="block">{TEXTES_REVEIL.sousTexte}</span>
              </p>
            ) : (
              <>
                <p className="flex-1">{messagePourCode("SERVICE_INDISPONIBLE")}</p>
                <Button variant="secondary" onClick={relancerRequetes}>
                  {TEXTES_REVEIL.reessayer}
                </Button>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
