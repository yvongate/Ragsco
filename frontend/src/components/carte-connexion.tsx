"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { LoaderCircle, TriangleAlert } from "lucide-react";
import { AccesRefuse } from "@/components/acces-refuse";
import { LogoGithub } from "@/components/logo-github";
import { Button } from "@/components/ui/button";
import { ErreurApi, requete } from "@/lib/api/client";
import { consommerMessageConnexion, type MessageConnexion } from "@/lib/auth/message-connexion";
import { memoriserRetour } from "@/lib/auth/retour";
import { espacePourRole, memoriserProfil, type Profil } from "@/lib/auth/session";
import { clientSupabase } from "@/lib/auth/supabase";
import { MESSAGES_ERREURS, TEXTES_CONNEXION, TEXTES_EXPIRATION } from "@/lib/messages";

const TEXTE_MESSAGE: Record<MessageConnexion, string> = {
  echec: TEXTES_CONNEXION.echec,
  EMAIL_ABSENT: MESSAGES_ERREURS.EMAIL_ABSENT,
  RATE_LIMITED: TEXTES_CONNEXION.limite,
  COMPTE_SUPPRIME: TEXTES_CONNEXION.compteSupprime,
};

// Carte de connexion unique : logo, une phrase, « Continuer avec GitHub ». Aucun autre champ.
// variante « expiree » : même carte avec « Votre connexion a expiré. Reconnectez-vous. ».
export function CarteConnexion({ variante = "connexion" }: { variante?: "connexion" | "expiree" }) {
  const router = useRouter();
  const [occupe, setOccupe] = useState(false);
  const [message, setMessage] = useState<MessageConnexion | null>(null);
  const [desactive, setDesactive] = useState(false);
  // Garde synchrone : un double clic ne démarre qu'une seule authentification.
  const demarre = useRef(false);

  useEffect(() => {
    // `retour` : mémorisé seulement s'il est interne ; l'URL ne le garde pas à travers GitHub.
    memoriserRetour(new URLSearchParams(window.location.search).get("retour"));
    // Message de retour (consommé une seule fois, même si l'effet est rejoué en mode strict).
    void Promise.resolve().then(() => {
      const retour = consommerMessageConnexion();
      if (retour) setMessage(retour);
    });

    // Retour arrière depuis GitHub (page restaurée du cache) : le bouton redevient actif.
    const surAffichage = (e: PageTransitionEvent) => {
      if (e.persisted) {
        demarre.current = false;
        setOccupe(false);
      }
    };
    window.addEventListener("pageshow", surAffichage);

    // Déjà connecté : direction son espace, sans nouvelle authentification GitHub.
    let annule = false;
    if (variante === "connexion") {
      void (async () => {
        try {
          const { data } = await clientSupabase().auth.getSession();
          if (!data.session || annule) return;
          const profil = await requete<Profil>("/api/v1/me", { silencieux: true });
          // Un clic sur le bouton a déjà lancé l'authentification : pas de redirection concurrente.
          if (annule || demarre.current) return;
          memoriserProfil(profil);
          router.replace(espacePourRole(profil.role));
        } catch (e) {
          if (!annule && e instanceof ErreurApi && e.code === "COMPTE_DESACTIVE") setDesactive(true);
        }
      })();
    }
    return () => {
      annule = true;
      window.removeEventListener("pageshow", surAffichage);
    };
  }, [router, variante]);

  async function demarrer() {
    if (demarre.current) return;
    demarre.current = true;
    setOccupe(true);
    setMessage(null);
    try {
      const { error } = await clientSupabase().auth.signInWithOAuth({
        provider: "github",
        options: { redirectTo: `${window.location.origin}/auth/callback` },
      });
      if (error) throw error;
      // Redirection vers GitHub en cours : le bouton reste occupé.
    } catch {
      demarre.current = false;
      setOccupe(false);
      setMessage("echec");
    }
  }

  if (desactive) return <AccesRefuse variante="desactive" />;

  return (
    <main className="flex min-h-dvh items-center justify-center bg-bg p-4">
      <section className="elev-1 w-full max-w-[400px] rounded-lg border border-border bg-surface-raised p-6 text-center">
        <span
          aria-hidden="true"
          className="mx-auto mb-3 flex size-10 items-center justify-center rounded-md bg-accent text-on-accent title"
        >
          R
        </span>
        <h1 className="title text-ink">{TEXTES_CONNEXION.marque}</h1>
        {variante === "expiree" ? (
          <p role="status" className="body mt-2 text-ink">
            {TEXTES_EXPIRATION.message}
          </p>
        ) : (
          <p className="body mt-2 text-ink-muted">{TEXTES_CONNEXION.phrase}</p>
        )}
        <Button
          variant="secondary"
          size="large"
          className="mt-6 w-full"
          onClick={() => void demarrer()}
          disabled={occupe}
          aria-busy={occupe ? "true" : undefined}
        >
          {occupe ? (
            <LoaderCircle className="pulse-lent size-5" aria-hidden="true" />
          ) : (
            <LogoGithub />
          )}
          {occupe
            ? TEXTES_CONNEXION.occupe
            : variante === "expiree"
              ? TEXTES_EXPIRATION.bouton
              : TEXTES_CONNEXION.bouton}
        </Button>
        {message === "COMPTE_SUPPRIME" && (
          <p role="status" className="body mt-4 text-ink">
            {TEXTE_MESSAGE.COMPTE_SUPPRIME}
          </p>
        )}
        {message && message !== "COMPTE_SUPPRIME" && (
          <div
            role="alert"
            className="body mt-4 flex items-start gap-2 rounded-md border border-border bg-surface p-3 text-left text-ink"
          >
            <TriangleAlert className="mt-0.5 size-4 shrink-0 text-danger" aria-hidden="true" />
            <span>{TEXTE_MESSAGE[message]}</span>
          </div>
        )}
      </section>
    </main>
  );
}
