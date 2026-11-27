"use client";

import {
  createContext,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
  type RefObject,
} from "react";
import type { SourceAffichee } from "@/lib/sources/presentation";

// État du panneau d'extrait (story 3.9), partagé entre les citations [n], les chips de sources et le panneau
// lui-même : un seul panneau à la fois (jamais deux feuilles empilées), fourni par la vue de la Session.

/** Panneau ouvert : la Réponse (`cle`), ses Sources dans l'ordre et la Source affichée (`index`). */
export interface PanneauOuvert {
  cle: string;
  sources: readonly SourceAffichee[];
  index: number;
}

export interface ControlePanneau {
  /** Session des Sources (chemin de l'image de page, story 3.10) ; nulle hors d'une Session : pas d'image. */
  sessionId: string | null;
  ouvert: PanneauOuvert | null;
  /** Source affichée (citation « active ») ; nul si le panneau est fermé. */
  actif: { cle: string; ordre: number; sourceId: string } | null;
  /** Élément qui a ouvert le panneau : le focus lui est rendu à la fermeture. */
  declencheur: RefObject<HTMLElement | null>;
  /** Élément de repli pour le focus si le déclencheur n'est plus dans la page. */
  repliFocus: () => HTMLElement | null;
  ouvrir: (cle: string, sources: readonly SourceAffichee[], ordre: number, declencheur: HTMLElement | null) => void;
  aller: (index: number) => void;
  fermer: () => void;
}

export const ContextePanneau = createContext<ControlePanneau | null>(null);

/** Sources de la Réponse dont le texte est rendu : lues par les citations [n]. */
export interface SourcesReponse {
  cle: string;
  sources: readonly SourceAffichee[];
}
export const ContexteSourcesReponse = createContext<SourcesReponse | null>(null);

export function FournisseurPanneau({
  children,
  repliFocus,
  sessionId = null,
}: {
  children: ReactNode;
  sessionId?: string | null;
  /** Élément stable qui reçoit le focus si le déclencheur a disparu à la fermeture (titre de la conversation). */
  repliFocus?: () => HTMLElement | null;
}) {
  const [ouvert, setOuvert] = useState<PanneauOuvert | null>(null);
  const declencheur = useRef<HTMLElement | null>(null);
  const repli = useRef(repliFocus);
  useEffect(() => {
    repli.current = repliFocus;
  });
  const ouvrir = useCallback<ControlePanneau["ouvrir"]>((cle, sources, ordre, el) => {
    const index = sources.findIndex((s) => s.ordre === ordre);
    if (index < 0) return;
    declencheur.current = el;
    setOuvert({ cle, sources, index });
  }, []);
  const aller = useCallback((index: number) => {
    setOuvert((p) => (p && index >= 0 && index < p.sources.length ? { ...p, index } : p));
  }, []);
  const fermer = useCallback(() => setOuvert(null), []);
  const valeur = useMemo<ControlePanneau>(
    () => ({
      sessionId,
      ouvert,
      actif: ouvert
        ? { cle: ouvert.cle, ordre: ouvert.sources[ouvert.index].ordre, sourceId: ouvert.sources[ouvert.index].id }
        : null,
      declencheur,
      repliFocus: () => repli.current?.() ?? null,
      ouvrir,
      aller,
      fermer,
    }),
    [sessionId, ouvert, ouvrir, aller, fermer],
  );
  return <ContextePanneau.Provider value={valeur}>{children}</ContextePanneau.Provider>;
}

/** `feuille` sous 821 px, `volet` (superposé, sans voile) de 821 à 1239 px, `pousse` (colonne de lecture poussée) dès 1240 px. */
export type ModePanneau = "feuille" | "volet" | "pousse";

export const LARGEUR_VOLET_PX = 821;
export const LARGEUR_POUSSE_PX = 1240;

const REQUETE_VOLET = `(min-width: ${LARGEUR_VOLET_PX}px)`;
const REQUETE_POUSSE = `(min-width: ${LARGEUR_POUSSE_PX}px)`;

function abonnerLargeur(rappel: () => void): () => void {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return () => {};
  const listes = [window.matchMedia(REQUETE_VOLET), window.matchMedia(REQUETE_POUSSE)];
  listes.forEach((l) => l.addEventListener?.("change", rappel));
  return () => listes.forEach((l) => l.removeEventListener?.("change", rappel));
}

function lireModePanneau(): ModePanneau {
  // Sans `matchMedia` (rendu isolé) : ordinateur, volet superposé.
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return "volet";
  if (window.matchMedia(REQUETE_POUSSE).matches === true) return "pousse";
  return window.matchMedia(REQUETE_VOLET).matches === true ? "volet" : "feuille";
}

export function useModePanneau(): ModePanneau {
  return useSyncExternalStore(abonnerLargeur, lireModePanneau, () => "volet");
}
