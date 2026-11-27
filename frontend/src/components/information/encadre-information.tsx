"use client";

import { useState } from "react";
import { Info, TriangleAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ErreurApi } from "@/lib/api/client";
import { appelerApi, lireProfilEnCache, memoriserProfil } from "@/lib/auth/session";
import { useProfilEnCache } from "@/lib/auth/use-profil";
import { TEXTES_INFORMATION } from "@/lib/messages";

// Garde de double clic au niveau du module : survit à un remontage pendant l'envoi.
let envoiEnCours = false;

/** Pour les tests. */
export function reinitialiserEnvoiInformation(): void {
  envoiEnCours = false;
}

// Codes pour lesquels l'écran dédié prend le relais : aucun message de réessai.
const CODES_SANS_MESSAGE = new Set(["CONNEXION_EXPIREE", "COMPTE_DESACTIVE"]);

// Encadré d'information de première connexion (Étudiant, sur /accueil). Non bloquant : la page
// reste utilisable. « J'ai compris » met le profil en cache à jour aussitôt (l'encadré disparaît)
// puis enregistre ; en cas d'échec le profil est restauré (même identifiant seulement), l'encadré
// revient avec un avertissement (icône, sans rouge) et un réessai.
export function EncadreInformation() {
  const profil = useProfilEnCache();
  const [echec, setEchec] = useState(false);

  const comprendre = () => {
    const courant = lireProfilEnCache();
    if (envoiEnCours || !courant) return; // double clic : une seule requête
    envoiEnCours = true;
    const id = courant.id;
    setEchec(false);
    memoriserProfil({ ...courant, information_vue: true });
    appelerApi("/api/v1/me/information-vue", { method: "POST" }).then(
      () => {
        envoiEnCours = false;
      },
      (e: unknown) => {
        envoiEnCours = false;
        const actuel = lireProfilEnCache();
        if (actuel?.id === id) memoriserProfil({ ...actuel, information_vue: false });
        if (e instanceof ErreurApi && CODES_SANS_MESSAGE.has(e.code)) return;
        setEchec(true);
      },
    );
  };

  const concerne = profil?.role === "etudiant" && !profil.information_vue;
  if (!concerne && !echec) return null;

  return (
    <div className="flex flex-col gap-2">
      {concerne && (
        <aside
          aria-label={TEXTES_INFORMATION.encadre}
          className="flex flex-col gap-3 rounded-md border border-border bg-surface p-4 min-[560px]:flex-row min-[560px]:items-center"
        >
          <Info aria-hidden="true" className="size-5 shrink-0 text-ink-muted" />
          <p className="body flex-1 text-ink">{TEXTES_INFORMATION.texte}</p>
          <Button variant="secondary" onClick={comprendre}>
            {TEXTES_INFORMATION.compris}
          </Button>
        </aside>
      )}
      <div role="status" className="empty:hidden">
        {echec && (
          <p className="body flex items-start gap-2 text-ink">
            <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-warning" />
            {TEXTES_INFORMATION.echecEnregistrement}
          </p>
        )}
      </div>
    </div>
  );
}
