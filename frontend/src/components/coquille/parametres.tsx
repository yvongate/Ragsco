"use client";

import { useId, useRef, useState } from "react";
import { Check, Monitor, Moon, Sun, TriangleAlert, type LucideIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ErreurApi } from "@/lib/api/client";
import { useProfilEnCache } from "@/lib/auth/use-profil";
import { TEXTES_COQUILLE, TEXTES_INFORMATION, TEXTES_PARAMETRES, texteConservation } from "@/lib/messages";
import { choisirMode } from "@/lib/theme/enregistrement";
import { MODES, type ModeAffichage } from "@/lib/theme/mode";
import { useMode } from "@/lib/theme/use-mode";
import { cn } from "@/lib/utils";
import { SuppressionCompte } from "./suppression-compte";
import { SuppressionHistorique } from "./suppression-historique";
import { useDeconnexion } from "./use-deconnexion";

const ICONES: Record<ModeAffichage, LucideIcon> = { clair: Sun, sombre: Moon, systeme: Monitor };

// Page « Paramètres » (Étudiant et Administrateur) : mode d'affichage et déconnexion ; Étudiant : historique et suppression du compte.
// Le mode choisi est appliqué aussitôt ; si l'enregistrement échoue, il reste appliqué localement
// et un avertissement (icône, sans rouge) l'indique.
export function Parametres() {
  const mode = useMode();
  const [echec, setEchec] = useState(false);
  const derniereDemande = useRef(0);
  const { occupe, lancer } = useDeconnexion();
  // Lien de conservation des données : Étudiant seulement (l'Administrateur n'a que le mode et la déconnexion).
  const etudiant = useProfilEnCache()?.role === "etudiant";
  const [donneesOuvertes, setDonneesOuvertes] = useState(false);
  const idDonnees = useId();

  const choisir = (nouveau: ModeAffichage) => {
    const numero = ++derniereDemande.current;
    setEchec(false);
    choisirMode(nouveau).catch((e: unknown) => {
      // Connexion expirée : l'écran dédié prend le relais ; sinon avertissement (seul le dernier choix compte).
      if (e instanceof ErreurApi && e.code === "CONNEXION_EXPIREE") return;
      if (numero === derniereDemande.current) setEchec(true);
    });
  };

  return (
    <div className="flex flex-col gap-6">
      <h1 className="display text-ink">{TEXTES_PARAMETRES.titre}</h1>

      <section aria-labelledby="titre-mode" className="flex flex-col gap-3">
        <h2 id="titre-mode" className="title text-ink">
          {TEXTES_PARAMETRES.modeTitre}
        </h2>
        <p className="body text-ink-muted">{TEXTES_PARAMETRES.modeAide}</p>
        <div role="radiogroup" aria-labelledby="titre-mode" className="flex flex-col gap-2 min-[560px]:flex-row">
          {MODES.map((m) => {
            const Icone = ICONES[m];
            const actif = mode === m;
            return (
              <label
                key={m}
                className={cn(
                  "relative flex min-h-touch flex-1 cursor-pointer items-center gap-3 rounded-md border bg-surface-raised px-4 body text-ink has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-focus-ring hover:bg-surface",
                  actif ? "border-accent-vis" : "border-border-strong",
                )}
              >
                <input
                  type="radio"
                  name="mode-affichage"
                  value={m}
                  checked={actif}
                  onChange={() => choisir(m)}
                  className="sr-only"
                />
                <Icone aria-hidden="true" className="size-4 shrink-0 text-ink-muted" />
                <span className="flex-1">{TEXTES_PARAMETRES.modes[m]}</span>
                {actif && (
                  <>
                    <Check aria-hidden="true" className="size-4 shrink-0 text-accent-ink" />
                    <span className="sr-only">{TEXTES_PARAMETRES.modeActif}</span>
                  </>
                )}
              </label>
            );
          })}
        </div>
        <div role="status" className="min-h-6">
          {echec && (
            <p className="body flex items-start gap-2 text-ink">
              <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-warning" />
              {TEXTES_PARAMETRES.echecEnregistrement}
            </p>
          )}
        </div>
      </section>

      {etudiant && <SuppressionHistorique />}

      {etudiant && <SuppressionCompte />}

      {etudiant && (
        <section className="flex flex-col gap-2">
          <button
            type="button"
            aria-expanded={donneesOuvertes}
            aria-controls={idDonnees}
            onClick={() => setDonneesOuvertes((o) => !o)}
            className="body min-h-touch self-start rounded-md text-ink-muted underline underline-offset-4 outline-none hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
          >
            {TEXTES_INFORMATION.lienDonnees}
          </button>
          <p id={idDonnees} hidden={!donneesOuvertes} className="body text-ink">
            {texteConservation()}
          </p>
        </section>
      )}

      <div>
        <Button variant="secondary" disabled={occupe} onClick={lancer}>
          {TEXTES_COQUILLE.deconnexion}
        </Button>
      </div>
    </div>
  );
}
