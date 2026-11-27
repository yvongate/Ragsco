"use client";

import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { AccesRefuse } from "@/components/acces-refuse";
import { Coquille } from "@/components/coquille/coquille";
import { ErreurApi } from "@/lib/api/client";
import { poserMessageConnexion } from "@/lib/auth/message-connexion";
import {
  appelerApi,
  espacePourRole,
  memoriserProfil,
  purgerSessionLocale,
  type Profil,
} from "@/lib/auth/session";
import { clientSupabase } from "@/lib/auth/supabase";
import { Button } from "@/components/ui/button";
import { TEXTES_REVEIL, messagePourCode } from "@/lib/messages";
import { appliquerModeDuProfil, versionDuChoix } from "@/lib/theme/enregistrement";

type Etat =
  | { type: "verification" }
  | { type: "chargement" }
  | { type: "ok" }
  | { type: "refuse" }
  | { type: "desactive" }
  | { type: "erreur"; code: string }
  | { type: "redirection" };

type Signaler = (e: unknown) => void;

const ContexteEspace = createContext<{ profil: Profil | null; signaler: Signaler } | null>(null);

// Garde d'application et coquille unique. Le contrôle réel repose sur les 403 du serveur ; les
// redirections du client ne sont qu'un confort. Montée une seule fois par le layout `(application)` :
// la coquille persiste entre les pages. Session locale vérifiée, puis GET /api/v1/me : nom, rôle et
// navigation ne sont rendus qu'avec cette réponse (squelettes avant, jamais le cache).
// Compte désactivé, accès refusé, connexion expirée : écrans des stories 1.5/1.6, sans coquille.
export function GardeApplication({ children }: { children: ReactNode }) {
  const router = useRouter();
  const [etat, setEtat] = useState<Etat>({ type: "verification" });
  const [profil, setProfil] = useState<Profil | null>(null);

  const signaler = useCallback<Signaler>(
    (e) => {
      const code = e instanceof ErreurApi ? e.code : "ERREUR_INCONNUE";
      if (code === "COMPTE_DESACTIVE") setEtat({ type: "desactive" });
      else if (code === "ACCES_REFUSE") setEtat({ type: "refuse" });
      else if (code === "EMAIL_ABSENT") {
        void (async () => {
          await purgerSessionLocale();
          poserMessageConnexion("EMAIL_ABSENT");
          router.replace("/");
          setEtat({ type: "redirection" });
        })();
      } else if (code === "CONNEXION_EXPIREE") {
        // Déjà traité par appelerApi (navigation vers l'écran de connexion expirée).
        setEtat({ type: "redirection" });
      } else setEtat({ type: "erreur", code });
    },
    [router],
  );

  useEffect(() => {
    let annule = false;
    void (async () => {
      try {
        const { data } = await clientSupabase().auth.getSession();
        if (!data.session) {
          router.replace("/");
          if (!annule) setEtat({ type: "redirection" });
          return;
        }
        // Session locale présente : la coquille s'affiche aussitôt, avec des squelettes.
        if (!annule) setEtat({ type: "chargement" });
        const version = versionDuChoix();
        const moi = await appelerApi<Profil>("/api/v1/me");
        // Réponse vide : jamais une coquille sans profil.
        if (!moi) throw new ErreurApi("ERREUR_INCONNUE", 0);
        if (annule) return;
        memoriserProfil(moi);
        appliquerModeDuProfil(moi, version);
        setProfil(moi);
        setEtat({ type: "ok" });
      } catch (e) {
        if (!annule) signaler(e);
      }
    })();
    return () => {
      annule = true;
    };
  }, [router, signaler]);

  switch (etat.type) {
    case "ok":
    case "chargement":
      return (
        <ContexteEspace.Provider value={{ profil, signaler }}>
          <Coquille profil={profil} chargement={etat.type === "chargement"} surAcces={signaler}>
            {children}
          </Coquille>
        </ContexteEspace.Provider>
      );
    case "refuse":
      return <AccesRefuse variante="administration" />;
    case "desactive":
      return <AccesRefuse variante="desactive" />;
    case "erreur":
      return (
        <main className="flex min-h-dvh flex-col items-center justify-center gap-4 bg-bg p-4">
          <p role="alert" className="body text-ink">
            {messagePourCode(etat.code)}
          </p>
          <Button variant="secondary" onClick={() => window.location.reload()}>
            {TEXTES_REVEIL.reessayer}
          </Button>
        </main>
      );
    default:
      // Vérification de la session locale (quelques millisecondes) ou redirection en cours :
      // fond neutre, ni coquille ni spinner.
      return <div className="min-h-dvh bg-bg" aria-busy="true" />;
  }
}

// Contrôle d'espace des layouts de groupe. Étudiant : un Administrateur est renvoyé vers /admin.
// Administrateur : GET /api/v1/admin/acces (204, sinon 403 ACCES_REFUSE). « tous » : aucun contrôle
// supplémentaire. Le contenu n'est rendu qu'une fois le contrôle passé.
export function ControleEspace({
  espace,
  children,
}: {
  espace: "etudiant" | "admin" | "tous";
  children: ReactNode;
}) {
  const contexte = useContext(ContexteEspace);
  const router = useRouter();
  const profil = contexte?.profil ?? null;
  const signaler = contexte?.signaler;
  const [accesAdmin, setAccesAdmin] = useState(false);
  const role = profil?.role;

  const redirige = espace === "etudiant" && role === "administrateur";

  useEffect(() => {
    if (redirige && role) router.replace(espacePourRole(role));
  }, [redirige, role, router]);

  useEffect(() => {
    if (espace !== "admin" || !profil) return;
    let annule = false;
    appelerApi("/api/v1/admin/acces").then(
      () => {
        if (!annule) setAccesAdmin(true);
      },
      (e: unknown) => {
        if (!annule) signaler?.(e);
      },
    );
    return () => {
      annule = true;
    };
  }, [espace, profil, signaler]);

  if (!profil || redirige || (espace === "admin" && !accesAdmin)) {
    return <div aria-hidden="true" data-testid="controle-en-cours" />;
  }
  return <>{children}</>;
}
