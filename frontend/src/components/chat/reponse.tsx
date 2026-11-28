"use client";

import { useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { BlocHorsCours } from "@/components/chat/bloc-hors-cours";
import { ContexteSuivi } from "@/components/chat/contexte-suivi";
import { ContenuMarkdown } from "@/components/chat/markdown";
import { Message } from "@/components/chat/message";
import { Info } from "lucide-react";
import { SourcesDeCours } from "@/components/sources/sources-de-cours";
import { SourcesWeb } from "@/components/sources/sources-web";
import { decouperReponse } from "@/lib/complement";
import { TEXTES_REPONSE } from "@/lib/messages";
import { masquerMarqueurPartiel } from "@/lib/sources/citations";
import { sourcesCitables, sourcesDeCours, sourcesWeb } from "@/lib/sources/presentation";
import type { SourceCiteeFlux } from "@/lib/sse/evenements";

const REQUETE_MOUVEMENT_REDUIT = "(prefers-reduced-motion: reduce)";
/** Sous mouvement réduit : le texte avance au plus toutes les 500 ms, ou à chaque paragraphe terminé. */
export const DELAI_BLOCS_MS = 500;
/** Regroupement du rendu pendant la génération : le Markdown n'est pas re-analysé à chaque jeton. */
export const DELAI_RENDU_MS = 80;
const AUCUNE_SOURCE: readonly SourceCiteeFlux[] = [];

function abonnerMouvement(rappel: () => void): () => void {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return () => {};
  const liste = window.matchMedia(REQUETE_MOUVEMENT_REDUIT);
  liste.addEventListener?.("change", rappel);
  return () => liste.removeEventListener?.("change", rappel);
}

function lireMouvementReduit(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
  return window.matchMedia(REQUETE_MOUVEMENT_REDUIT).matches === true;
}

/** `prefers-reduced-motion: reduce` actif (faux sans `matchMedia`). */
export function useMouvementReduit(): boolean {
  return useSyncExternalStore(abonnerMouvement, lireMouvementReduit, () => false);
}

/**
 * Texte à afficher. Normal : tout le texte reçu, au fil de l'eau. Sous mouvement réduit pendant la
 * génération : par blocs, soit jusqu'au dernier paragraphe terminé (saut de ligne double), soit tout le
 * texte reçu toutes les 500 ms. La fin de génération affiche toujours tout.
 */
export function useTexteAffiche(texte: string, enGeneration: boolean, reduit: boolean): string {
  const [vu, setVu] = useState("");
  const dernier = useRef(texte);
  useEffect(() => {
    dernier.current = texte;
  });
  const parBlocs = reduit && enGeneration;
  useEffect(() => {
    if (!parBlocs) return;
    const minuteur = setInterval(() => setVu(dernier.current), DELAI_BLOCS_MS);
    return () => clearInterval(minuteur);
  }, [parBlocs]);
  if (!parBlocs) return texte;
  const coupure = texte.lastIndexOf("\n\n");
  const paragraphes = coupure >= 0 ? texte.slice(0, coupure + 2) : "";
  const retenu = texte.startsWith(vu) ? vu : "";
  return retenu.length >= paragraphes.length ? retenu : paragraphes;
}

/**
 * Texte à analyser en Markdown : pendant la génération, au plus une mise à jour toutes les `DELAI_RENDU_MS`
 * (la première un délai après le premier jeton) ; la fin de génération affiche aussitôt tout le texte.
 */
export function useTexteRegroupe(texte: string, enGeneration: boolean): string {
  const [rendu, setRendu] = useState(texte);
  const dernier = useRef(texte);
  useEffect(() => {
    dernier.current = texte;
  });
  const minuteur = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => {
    if (!enGeneration || minuteur.current !== null) return;
    minuteur.current = setTimeout(() => {
      minuteur.current = null;
      setRendu(dernier.current);
    }, DELAI_RENDU_MS);
  }, [texte, enGeneration]);
  useEffect(
    () => () => {
      if (minuteur.current !== null) clearTimeout(minuteur.current);
      minuteur.current = null;
    },
    [],
  );
  return enGeneration ? rendu : texte;
}

/**
 * Réponse de l'assistant (`message-answer`) : sans bulle, pleine colonne, avatar de marque, texte Markdown
 * assaini. `enGeneration` : curseur discret en fin de texte (absent sous mouvement réduit, où le texte
 * arrive par blocs). `animee` : fondu avec 6 px de translation à l'apparition d'une Réponse en direct.
 */
export function Reponse({
  texte,
  enGeneration = false,
  aboutie = false,
  animee = false,
  cle = "",
  sources,
  ouvertureWeb = false,
  webNonConsulte = false,
  actions = null,
  noteId,
}: {
  texte: string;
  enGeneration?: boolean;
  /** Réponse terminée avec le statut `ok` ; faux pendant la génération, après une interruption ou une erreur. */
  aboutie?: boolean;
  animee?: boolean;
  /** Identifiant de la Réponse (message) : relie ses citations au panneau d'extrait. */
  cle?: string;
  /**
   * Sources de la Réponse. `undefined` : marqueurs `[n]` non traités ; `null` : `sources` pas encore arrivé
   * (génération), marqueurs masqués ; tableau : citations pour les numéros connus, marqueurs inconnus retirés.
   */
  sources?: readonly SourceCiteeFlux[] | null;
  /** Décision `web` (story 3.11) : phrase fixe affichée AVANT le texte, jamais écrite par le modèle. */
  ouvertureWeb?: boolean;
  /** Le complément web n'a pas pu être consulté : note sous la Réponse (jamais pour l'aveu, qui n'utilise pas `Reponse`). */
  webNonConsulte?: boolean;
  /** Rangée d'actions (story 3.12) sous la Réponse ; nulle pendant la génération. */
  actions?: ReactNode;
  /** Identifiant de la note de sujet sensible rattachée à la Réponse (aria-describedby de l'article). */
  noteId?: string;
}) {
  const reduit = useMouvementReduit();
  const parBlocs = useTexteAffiche(texte, enGeneration, reduit);
  const regroupe = useTexteRegroupe(texte, enGeneration);
  const affiche = reduit ? parBlocs : regroupe;
  // Le suivi du défilement se déclenche sur le texte AFFICHÉ (par blocs sous mouvement réduit), pas sur le texte reçu.
  const suivre = useContext(ContexteSuivi);
  useEffect(() => {
    suivre?.();
  }, [affiche, suivre]);
  // Cours PUIS web : même numérotation continue pour les citations [n] et le parcours du panneau.
  const citables = useMemo(() => (sources == null ? sources : sourcesCitables(sources)), [sources]);
  const cours = useMemo(() => sourcesDeCours(citables), [citables]);
  const web = useMemo(() => sourcesWeb(citables), [citables]);
  const pourMarkdown = citables === undefined ? undefined : (citables ?? AUCUNE_SOURCE);
  // Partie cours et complément « Hors de vos cours » (story 9.3).
  const { cours: partieCours, complement, porteMarqueur } = useMemo(
    () => decouperReponse(affiche, { partielle: !aboutie }),
    [affiche, aboutie],
  );
  // Un marqueur encore incomplet (`[`, `[1`, `[1, `) est masqué tant que la génération dure, avant ET après `sources`.
  const texteMd = citables !== undefined && enGeneration ? masquerMarqueurPartiel(partieCours) : partieCours;
  const curseur = enGeneration && !reduit;
  return (
    <Message role="reponse" animee={animee && !reduit} curseur={curseur && complement === ""} decritPar={noteId}>
      {/* La phrase du web ne vaut jamais pour une réponse qui porte le marqueur : son complément ne vient pas du web. */}
      {ouvertureWeb && !porteMarqueur && (
        <p data-testid="ouverture-web" className="mb-3 font-medium text-ink">
          {TEXTES_REPONSE.ouvertureWeb}
        </p>
      )}
      {complement !== "" && partieCours === "" && aboutie && !enGeneration && (
        <p data-testid="sans-partie-cours">{TEXTES_REPONSE.horsCoursSansCours}</p>
      )}
      {/* Zone du texte : cible de la sélection de repli quand la copie est refusée (story 3.12). */}
      <div data-texte-reponse="">
        <ContenuMarkdown texte={texteMd} cle={cle} sources={pourMarkdown} />
      </div>
      {/* Chips : seulement à la fin de la génération, jamais sans Source ; deux groupes séparés, cours puis web. */}
      {!enGeneration && citables && cours.length > 0 && <SourcesDeCours cle={cle} sources={cours} toutes={citables} />}
      {!enGeneration && citables && web.length > 0 && <SourcesWeb cle={cle} sources={web} toutes={citables} />}
      {!enGeneration && webNonConsulte && (
        <p data-testid="note-web-non-consulte" className="body mt-3 flex items-start gap-2 rounded-lg bg-surface px-4 py-2 text-ink">
          <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0 [stroke-width:1.75]" />
          {TEXTES_REPONSE.webNonConsulte}
        </p>
      )}
      {complement !== "" && <BlocHorsCours texte={complement} curseur={curseur} />}
      {!enGeneration && actions}
    </Message>
  );
}
