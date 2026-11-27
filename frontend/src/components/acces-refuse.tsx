"use client";

import Link from "next/link";
import { Ban, ShieldAlert } from "lucide-react";
import { Button, buttonVariants } from "@/components/ui/button";
import { changerDeCompte } from "@/lib/auth/session";
import { TEXTES_ACCES_REFUSE } from "@/lib/messages";
import { cn } from "@/lib/utils";

// Écran « Accès refusé ». Deux variantes :
// - administration (403 ACCES_REFUSE) : « Retour à l'accueil » ;
// - desactive (403 COMPTE_DESACTIVE) : « Changer de compte », jamais « Retour à l'accueil ».
export function AccesRefuse({ variante }: { variante: "administration" | "desactive" }) {
  const Icone = variante === "desactive" ? Ban : ShieldAlert;
  return (
    <main className="flex min-h-dvh items-center justify-center bg-bg p-4">
      <section className="elev-1 w-full max-w-[400px] rounded-lg border border-border bg-surface-raised p-6 text-center">
        <div className="mx-auto mb-4 flex size-12 items-center justify-center rounded-full bg-surface text-ink-muted">
          <Icone className="size-6" aria-hidden="true" />
        </div>
        <h1 className="title text-ink">{TEXTES_ACCES_REFUSE.titre}</h1>
        <p className="body mt-2 text-ink-muted">
          {variante === "desactive" ? TEXTES_ACCES_REFUSE.desactive : TEXTES_ACCES_REFUSE.administration}
        </p>
        <div className="mt-6">
          {variante === "desactive" ? (
            <Button className="w-full" size="large" onClick={() => void changerDeCompte()}>
              {TEXTES_ACCES_REFUSE.changerDeCompte}
            </Button>
          ) : (
            <Link href="/accueil" className={cn(buttonVariants({ size: "large" }), "w-full")}>
              {TEXTES_ACCES_REFUSE.retourAccueil}
            </Link>
          )}
        </div>
      </section>
    </main>
  );
}
