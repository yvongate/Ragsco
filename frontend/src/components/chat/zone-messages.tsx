"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { ArrowDown } from "lucide-react";
import { ContexteSuivi } from "@/components/chat/contexte-suivi";
import { ContexteToastCopie } from "@/components/chat/markdown";
import { Toast } from "@/components/documents/toast";
import { cn } from "@/lib/utils";
import { TEXTES_CONVERSATION, TEXTES_REPONSE } from "@/lib/messages";

/** Distance au bas de la page (px) sous laquelle l'Étudiant est « en bas » tant qu'il n'a pas manifesté d'intention de remonter. */
export const SEUIL_BAS_PX = 48;
/** Une fois remonté, seul un retour (presque) tout en bas, ou le bouton, reprend le suivi. */
export const SEUIL_REARMEMENT_PX = 4;
/** Glissement tactile (px) vers le bas de l'écran, donc vers le haut du contenu, qui vaut intention de remonter. */
const SEUIL_TACTILE_PX = 6;

function distanceDuBas(): number {
  const doc = document.documentElement;
  return doc.scrollHeight - (window.scrollY + window.innerHeight);
}

function allerAuBas(): void {
  window.scrollTo({ top: document.documentElement.scrollHeight, behavior: "auto" });
}

function estEditable(cible: EventTarget | null): boolean {
  if (!(cible instanceof HTMLElement)) return false;
  return cible.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(cible.tagName);
}

// Zone de conversation : composant local, gardé après examen de `message-scroller` de shadcn.io
// (spec-rebranchement-shadcn.md : le composant défile dans son propre conteneur). Le défilement est celui de la page.
//
// Suivi : tant que l'Étudiant n'est pas remonté, la page suit le contenu qui grandit. « Remonté » se décide
// sur une INTENTION explicite (molette vers le haut, glissement tactile vers le bas de l'écran, touches
// Haut, Page précédente, Début) : l'événement `scroll` qui suit ne réarme jamais le suivi tant que la
// distance au bas dépasse `SEUIL_REARMEMENT_PX`, même pour un petit déplacement. Le suivi reprend quand
// l'Étudiant redescend tout en bas, par le bouton « Aller en bas », ou à l'envoi d'une nouvelle question
// (`nouveau`). Repli : un défilement vers le haut à plus de `SEUIL_BAS_PX` du bas (barre de défilement).
// Chaque Réponse signale son texte AFFICHÉ (contexte `ContexteSuivi`), y compris par blocs sous mouvement réduit.
//
// Accessibilité : la zone est une région `aria-live="polite"`, mais chaque message est `aria-live="off"`
// (ni fragment ni apparition annoncés) : seul le paragraphe d'annonce de fin de génération est lu, une fois.
// Le bouton « Aller en bas » est hors de la région vivante. Les toasts de copie passent par un unique toast
// `role="status"`.
export function ZoneMessages({
  children,
  className,
  contenu = 0,
  nouveau = 0,
  anciens = 0,
}: {
  children: ReactNode;
  className?: string;
  /** Change à chaque ajout de contenu (fragment reçu) : déclenche le suivi si actif. */
  contenu?: number;
  /** Change quand un nouveau message est ajouté : reprend le suivi. */
  nouveau?: number;
  /** Change quand l'Étudiant demande la page antérieure (story 4.2) : le suivi s'arrête, les messages ajoutés au-dessus ne ramènent pas en bas. */
  anciens?: number;
}) {
  const suit = useRef(true);
  const dernierY = useRef(0);
  const [remonte, setRemonte] = useState(false);
  const [toast, setToast] = useState<{ message: string; id: number } | null>(null);

  useEffect(() => {
    dernierY.current = window.scrollY;
    const remonter = () => {
      suit.current = false;
      setRemonte(true);
    };
    const surDefilement = () => {
      const y = window.scrollY;
      const montee = y < dernierY.current;
      dernierY.current = y;
      const distance = distanceDuBas();
      if (distance <= SEUIL_REARMEMENT_PX || (suit.current && distance <= SEUIL_BAS_PX)) {
        suit.current = true;
        setRemonte(false);
      } else if (montee && suit.current) {
        remonter(); // repli : défilement vers le haut sans geste détecté (barre de défilement)
      }
    };
    const surMolette = (e: WheelEvent) => {
      if (e.deltaY < 0 && window.scrollY > 0) remonter();
    };
    let departY: number | null = null;
    const surToucherDebut = (e: TouchEvent) => {
      departY = e.touches[0]?.clientY ?? null;
    };
    const surToucherMouvement = (e: TouchEvent) => {
      const y = e.touches[0]?.clientY;
      if (departY !== null && y !== undefined && y - departY > SEUIL_TACTILE_PX && window.scrollY > 0) remonter();
    };
    const surTouche = (e: KeyboardEvent) => {
      if (estEditable(e.target) || e.altKey || e.ctrlKey || e.metaKey) return;
      if ((e.key === "ArrowUp" || e.key === "PageUp" || e.key === "Home") && window.scrollY > 0) remonter();
    };
    window.addEventListener("scroll", surDefilement, { passive: true });
    window.addEventListener("wheel", surMolette, { passive: true });
    window.addEventListener("touchstart", surToucherDebut, { passive: true });
    window.addEventListener("touchmove", surToucherMouvement, { passive: true });
    window.addEventListener("keydown", surTouche);
    return () => {
      window.removeEventListener("scroll", surDefilement);
      window.removeEventListener("wheel", surMolette);
      window.removeEventListener("touchstart", surToucherDebut);
      window.removeEventListener("touchmove", surToucherMouvement);
      window.removeEventListener("keydown", surTouche);
    };
  }, []);

  // Page antérieure demandée : le suivi cesse AVANT le rendu des messages ajoutés (effet de mise en page, antérieur aux
  // effets des Réponses qui demandent le suivi).
  useLayoutEffect(() => {
    if (anciens === 0) return;
    suit.current = false;
    const t = setTimeout(() => setRemonte(true), 0);
    return () => clearTimeout(t);
  }, [anciens]);

  // Nouveau message : le suivi reprend.
  useEffect(() => {
    if (nouveau === 0) return;
    suit.current = true;
    allerAuBas();
    dernierY.current = window.scrollY;
    const t = setTimeout(() => setRemonte(false), 0);
    return () => clearTimeout(t);
  }, [nouveau]);

  // Contenu qui grandit : suit la Réponse tant que l'Étudiant n'est pas remonté.
  useEffect(() => {
    if (contenu === 0 || !suit.current) return;
    allerAuBas();
    dernierY.current = window.scrollY;
  }, [contenu]);

  const reprendre = useCallback(() => {
    suit.current = true;
    setRemonte(false);
    allerAuBas();
    dernierY.current = window.scrollY;
  }, []);

  // Appelé par chaque Réponse après le rendu de son texte affiché.
  const suivre = useCallback(() => {
    if (!suit.current) return;
    allerAuBas();
    dernierY.current = window.scrollY;
  }, []);

  const annoncer = useCallback((message: string) => setToast((p) => ({ message, id: (p?.id ?? 0) + 1 })), []);

  return (
    <ContexteToastCopie.Provider value={annoncer}>
      <ContexteSuivi.Provider value={suivre}>
        <section
          aria-label={TEXTES_CONVERSATION.zone}
          aria-live="polite"
          className={cn("flex min-w-0 flex-col gap-6", className)}
        >
          {children}
        </section>
        {remonte && (
          <div className="pointer-events-none sticky bottom-28 z-10 flex h-0 justify-center overflow-visible">
            <button
              type="button"
              onClick={reprendre}
              className="label elev-1 pointer-events-auto inline-flex min-h-touch -translate-y-full items-center gap-2 rounded-full border border-border bg-surface-raised px-4 text-ink outline-none hover:bg-accent-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
            >
              <ArrowDown aria-hidden="true" className="size-4 shrink-0 [stroke-width:1.75]" />
              {TEXTES_REPONSE.allerEnBas}
            </button>
          </div>
        )}
        <Toast message={toast?.message ?? null} identifiant={toast?.id ?? 0} />
      </ContexteSuivi.Provider>
    </ContexteToastCopie.Provider>
  );
}
