"use client";

import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import Link from "next/link";
import { ChevronsUpDown, LogOut, Settings } from "lucide-react";
import type { Profil } from "@/lib/auth/session";
import { useCouche } from "@/lib/couches";
import { TEXTES_COQUILLE } from "@/lib/messages";
import { cn } from "@/lib/utils";
import { initiales, libelleProfil } from "./profil";
import { useDeconnexion } from "./use-deconnexion";

const ARTICLE =
  "flex min-h-touch w-full items-center gap-3 rounded-md px-3 body text-ink outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring";

const ENTREES = '[role="menuitem"]';

// Menu du profil en pied de barre : « Paramètres » et « Se déconnecter ». Échap ferme et rend le
// focus au déclencheur ; flèches haut et bas parcourent les entrées ; un clic ailleurs ferme.
export function MenuProfil({ profil, onNavigate }: { profil: Profil; onNavigate?: () => void }) {
  const [ouvert, setOuvert] = useState(false);
  const estSommet = useCouche(ouvert); // couche ouverte : Échap ne la franchit pas (UX-DR66)
  const racine = useRef<HTMLDivElement>(null);
  const declencheur = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const { occupe, lancer } = useDeconnexion();

  useEffect(() => {
    if (!ouvert) return;
    menu.current?.querySelector<HTMLElement>(ENTREES)?.focus();
    const surClic = (e: PointerEvent) => {
      if (racine.current && !racine.current.contains(e.target as Node)) setOuvert(false);
    };
    document.addEventListener("pointerdown", surClic);
    return () => document.removeEventListener("pointerdown", surClic);
  }, [ouvert]);

  const surTouche = (e: KeyboardEvent) => {
    if (!ouvert) return;
    if (e.key === "Escape") {
      if (e.nativeEvent.isComposing || e.keyCode === 229 || !estSommet()) return;
      // La couche la plus récente se ferme seule : le tiroir reste ouvert.
      e.stopPropagation();
      e.preventDefault();
      setOuvert(false);
      declencheur.current?.focus();
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const entrees = Array.from(menu.current?.querySelectorAll<HTMLElement>(ENTREES) ?? []);
      if (entrees.length === 0) return;
      const i = entrees.indexOf(document.activeElement as HTMLElement);
      const dernier = entrees.length - 1;
      // Hors des entrées (déclencheur) : bas va à la première, haut à la dernière.
      const suivant =
        i < 0
          ? e.key === "ArrowDown"
            ? 0
            : dernier
          : e.key === "ArrowDown"
            ? (i + 1) % entrees.length
            : (i - 1 + entrees.length) % entrees.length;
      entrees[suivant]?.focus();
    } else if (e.key === "Home" || e.key === "End") {
      e.preventDefault();
      const entrees = Array.from(menu.current?.querySelectorAll<HTMLElement>(ENTREES) ?? []);
      entrees[e.key === "Home" ? 0 : entrees.length - 1]?.focus();
    } else if (e.key === "Tab") {
      // Fermeture avec focus rendu au déclencheur ; Tab continue ensuite depuis celui-ci.
      setOuvert(false);
      declencheur.current?.focus();
    }
  };

  const libelle = libelleProfil(profil);
  return (
    <div ref={racine} className="relative" onKeyDown={surTouche}>
      <button
        ref={declencheur}
        type="button"
        aria-haspopup="menu"
        aria-expanded={ouvert}
        aria-label={`${TEXTES_COQUILLE.menuProfil} : ${libelle}`}
        onClick={() => setOuvert((o) => !o)}
        className={cn(ARTICLE, "px-2")}
      >
        <span
          aria-hidden="true"
          className="meta flex size-8 shrink-0 items-center justify-center rounded-full bg-accent-soft font-semibold text-accent-ink"
        >
          {initiales(profil)}
        </span>
        <span className="min-w-0 flex-1 truncate text-left">{libelle}</span>
        <ChevronsUpDown aria-hidden="true" className="size-4 shrink-0 text-ink-muted" />
      </button>
      {ouvert && (
        <div
          ref={menu}
          role="menu"
          aria-label={TEXTES_COQUILLE.menuProfil}
          className="elev-2 absolute inset-x-0 bottom-full z-50 mb-2 rounded-md border border-border bg-surface-raised p-1"
        >
          <Link
            href="/parametres"
            role="menuitem"
            className={ARTICLE}
            onClick={() => {
              setOuvert(false);
              onNavigate?.();
            }}
          >
            <Settings aria-hidden="true" className="size-4 shrink-0 text-ink-muted" />
            {TEXTES_COQUILLE.parametres}
          </Link>
          <button
            type="button"
            role="menuitem"
            disabled={occupe}
            onClick={lancer}
            className={cn(ARTICLE, "disabled:opacity-50")}
          >
            <LogOut aria-hidden="true" className="size-4 shrink-0 text-ink-muted" />
            {TEXTES_COQUILLE.deconnexion}
          </button>
        </div>
      )}
    </div>
  );
}
