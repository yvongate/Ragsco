"use client";

import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
  type MouseEvent,
} from "react";
import { ArrowUp, Square, TriangleAlert, WifiOff } from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { useEnLigne } from "@/components/chat/use-en-ligne";
import { BannerGuardrail } from "@/components/chat/banner-guardrail";
import { useLimiteEnvoi } from "@/components/chat/use-limite";
import { useProfilEnCache } from "@/lib/auth/use-profil";
import {
  LONGUEUR_MAX_QUESTION,
  TEXTES_COMPOSITEUR,
  TEXTES_GARDE_FOUS,
  TEXTES_PANNES,
  seuilCompteur,
  texteApproche,
  texteCompteur,
  texteTropLong,
} from "@/lib/messages";

// Valeurs de repli (16 px x 1,5 ; remplissage vertical de 2 x 10 px) quand le style calculé est absent.
const HAUTEUR_LIGNE = 24;
const REMPLISSAGE_VERTICAL = 20;
const LIGNES_MAX = 6;
/** Après un clic sur le bouton qui change de rôle (Envoyer devient Stop et inversement), les clics sont ignorés ce temps (double clic). */
export const DELAI_REBOND_MS = 400;

/** Pointeur principal fin (souris) : Entrée envoie. Sans `matchMedia`, on suppose un ordinateur. */
export function pointeurFin(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return true;
  return window.matchMedia("(pointer: fine)").matches;
}

export type ErreurCompositeur = "QUESTION_TROP_LONGUE" | null;

/**
 * Résultat d'un envoi. `undefined` (gestionnaire synchrone sans retour) ou `true` : succès.
 * `false`, `{ ok: false }` ou une promesse rejetée : échec, la saisie et le brouillon sont conservés.
 */
export type ResultatEnvoi = void | boolean | { ok: boolean };
export type SurEnvoyer = (question: string) => ResultatEnvoi | Promise<ResultatEnvoi>;

/** Interprète le résultat d'un gestionnaire d'envoi (attend une promesse éventuelle). */
export async function envoiReussi(appel: () => ResultatEnvoi | Promise<ResultatEnvoi>): Promise<boolean> {
  try {
    const r = await appel();
    if (r === false) return false;
    if (typeof r === "object" && r !== null && r.ok === false) return false;
    return true;
  } catch {
    return false;
  }
}

export type PropsComposer = {
  valeur: string;
  surChangement: (valeur: string) => void;
  /** Reçoit la question. Succès : le champ (et donc le brouillon) est vidé ; échec : conservé. */
  surEnvoyer: SurEnvoyer;
  /** Erreur renvoyée par le serveur (story 3.5) : la saisie n'est jamais modifiée. */
  erreur?: ErreurCompositeur;
  /** Un envoi est en cours chez le parent : le bouton est désactivé. */
  envoiEnCours?: boolean;
  /** Génération en cours : le bouton Stop remplace le bouton d'envoi, sans changer de taille (story 3.13). */
  enGeneration?: boolean;
  /** Arrête la génération (bouton Stop). Sans lui, le bouton d'envoi reste affiché. */
  surArreter?: () => void;
  /** Change à chaque « Reformuler » (story 5.3) : le focus passe dans le champ, curseur en fin de texte. 0 ou absent : rien. */
  focusCle?: number;
  className?: string;
};

// Compositeur de question : composant local minimal, gardé local après examen du composant
// `chat` de shadcn.io (spec-rebranchement-shadcn.md). Contrat : valeur, surChangement,
// surEnvoyer, erreur, envoiEnCours.
export function Composer({
  valeur,
  surChangement,
  surEnvoyer,
  erreur = null,
  envoiEnCours = false,
  enGeneration = false,
  surArreter,
  focusCle = 0,
  className,
}: PropsComposer) {
  const idNote = useId();
  const idCompteur = useId();
  const idErreur = useId();
  const zone = useRef<HTMLTextAreaElement>(null);
  const boutonAction = useRef<HTMLButtonElement>(null);
  const verrou = useRef(false);
  const composition = useRef(false);
  const valeurCourante = useRef(valeur);

  // Même règle que le serveur : points de code après suppression des espaces de bord. La limite en vigueur est celle du profil
  // (story 9.4 : plus grande quand un exercice peut être collé) ; absente, celle d'une question.
  const limiteQuestion = useProfilEnCache()?.longueur_max_question ?? LONGUEUR_MAX_QUESTION;
  const longueur = Array.from(valeur.trim()).length;
  const aCompteur = longueur >= seuilCompteur(limiteQuestion);
  const tropLong = longueur > limiteQuestion;
  const montrerErreur = tropLong || erreur === "QUESTION_TROP_LONGUE";
  const vide = valeur.trim() === "";
  // Hors ligne : envoi désactivé, saisie et brouillon conservés ; réactivé au retour de la connexion.
  const enLigne = useEnLigne();
  // Limite par minute (story 5.3) : envoi aria-disabled jusqu'à la fin du décompte, puis réactivé tout seul ; saisie conservée.
  // Un seul bandeau d'état à la fois, par priorité : hors ligne > limite par minute > réveil du serveur (celui-ci est dans la vue).
  const limite = useLimiteEnvoi();
  const bloque = vide || tropLong || envoiEnCours || !enLigne || limite.restant !== null;
  const arret = enGeneration && surArreter !== undefined;
  // Anti-rebond : le bouton change de rôle après un clic ; un second clic rapproché (double clic) ne doit jamais
  // déclencher l'action inverse. Verrouillé et « occupé » (aria-disabled) pendant DELAI_REBOND_MS.
  const [rebond, setRebond] = useState(false);
  const rebondActif = useRef(false);
  const minuteurVerrou = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (minuteurVerrou.current !== null) clearTimeout(minuteurVerrou.current);
    },
    [],
  );
  // Changements de rôle du bouton : un clic suivi d'UN seul changement est l'écho d'un double clic ; un second changement
  // (génération terminée entre-temps) rend le bouton à l'Étudiant.
  const changements = useRef(0);
  const changementsAuClic = useRef(0);
  useEffect(() => {
    changements.current += 1;
  }, [arret]);
  const verrouiller = () => {
    changementsAuClic.current = changements.current;
    rebondActif.current = true;
    setRebond(true);
    if (minuteurVerrou.current !== null) clearTimeout(minuteurVerrou.current);
    minuteurVerrou.current = setTimeout(() => {
      minuteurVerrou.current = null;
      rebondActif.current = false;
      setRebond(false);
    }, DELAI_REBOND_MS);
  };

  // Hauteur automatique, de 1 à 6 lignes (d'après le style calculé) ; au-delà, la zone défile.
  const ajuster = useCallback(() => {
    const el = zone.current;
    if (!el) return;
    const style = window.getComputedStyle(el);
    const ligne = parseFloat(style.lineHeight) || HAUTEUR_LIGNE;
    const remplissage =
      (parseFloat(style.paddingTop) || 0) + (parseFloat(style.paddingBottom) || 0) || REMPLISSAGE_VERTICAL;
    const max = LIGNES_MAX * ligne + remplissage;
    el.style.height = "auto";
    const hauteur = Math.min(Math.max(el.scrollHeight, ligne + remplissage), max);
    el.style.height = `${hauteur}px`;
    el.style.overflowY = el.scrollHeight > max ? "auto" : "hidden";
  }, []);

  useLayoutEffect(() => {
    valeurCourante.current = valeur;
    ajuster();
  }, [valeur, ajuster]);

  // « Reformuler » et dialogue de confirmation : focus dans le champ, curseur après le texte replacé ; si une génération est en cours
  // (envoi confirmé), le focus va au bouton Stop, qui a pris la place de l'envoi.
  const arretCourant = useRef(false);
  useEffect(() => {
    arretCourant.current = enGeneration && surArreter !== undefined;
  });
  useEffect(() => {
    const el = zone.current;
    if (focusCle === 0 || !el) return;
    if (arretCourant.current && boutonAction.current) {
      boutonAction.current.focus();
      return;
    }
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
  }, [focusCle]);

  // Recalcul au redimensionnement (rotation, zoom du texte, changement de largeur).
  useEffect(() => {
    window.addEventListener("resize", ajuster);
    const observateur = typeof ResizeObserver === "function" ? new ResizeObserver(ajuster) : null;
    if (observateur && zone.current) observateur.observe(zone.current);
    return () => {
      window.removeEventListener("resize", ajuster);
      observateur?.disconnect();
    };
  }, [ajuster]);

  const envoyer = async () => {
    if (bloque || verrou.current) return;
    verrou.current = true;
    const question = valeur;
    try {
      const ok = await envoiReussi(() => surEnvoyer(question));
      // Vidé seulement en cas de succès et si l'Étudiant n'a rien tapé entre-temps.
      if (ok && valeurCourante.current === question) surChangement("");
    } finally {
      verrou.current = false;
    }
  };

  const soumettre = (e: FormEvent) => {
    e.preventDefault();
    void envoyer();
  };

  // Bouton aria-disabled : reste dans l'ordre de tabulation mais ne fait rien.
  const surClicBouton = (e: MouseEvent<HTMLButtonElement>) => {
    if (rebondActif.current && changements.current - changementsAuClic.current <= 1) {
      e.preventDefault();
      return;
    }
    if (arret) {
      e.preventDefault();
      verrouiller();
      surArreter();
      return;
    }
    if (bloque) {
      e.preventDefault();
      return;
    }
    verrouiller(); // l'envoi va commuter le bouton en Stop
  };

  const surTouche = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== "Enter" || e.shiftKey) return;
    // Validation d'une composition (IME) : jamais un envoi (Safari : keyCode 229 après compositionend).
    if (e.nativeEvent.isComposing || e.keyCode === 229 || composition.current) return;
    if (!pointeurFin()) return; // pointeur grossier : Entrée insère un saut de ligne
    e.preventDefault();
    void envoyer();
  };

  const decrit = [idNote, aCompteur ? idCompteur : null, montrerErreur ? idErreur : null]
    .filter(Boolean)
    .join(" ");

  return (
    <form onSubmit={soumettre} className={cn("flex flex-col gap-2", className)}>
      {/* Région d'état PERMANENTE : le texte y apparaît et est annoncé (patron de la recherche en cours). Elle porte aussi
          l'annonce unique du franchissement de 80 % de la limite (au-delà de la limite, l'alerte prend le relais). */}
      <div role="status">
        <span className="sr-only">{aCompteur && !tropLong && erreur !== "QUESTION_TROP_LONGUE" ? texteApproche(limiteQuestion) : ""}</span>
        {!enLigne ? (
          <p className="body flex items-center gap-2 rounded-md border border-border bg-surface p-3 text-ink-muted">
            <WifiOff aria-hidden="true" className="size-5 shrink-0" />
            {TEXTES_PANNES.horsLigne}
          </p>
        ) : (
          limite.restant !== null && <BannerGuardrail variante="limite" restant={limite.restant} />
        )}
        <span className="sr-only">{limite.reactivation ? TEXTES_GARDE_FOUS.reactivation : ""}</span>
      </div>
      <div className="flex items-end gap-2 rounded-lg border border-border-strong bg-surface-raised p-2 focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-focus-ring">
        <textarea
          ref={zone}
          rows={1}
          value={valeur}
          onChange={(e) => surChangement(e.target.value)}
          onKeyDown={surTouche}
          onCompositionStart={() => {
            composition.current = true;
          }}
          onCompositionEnd={() => {
            composition.current = false;
          }}
          placeholder={TEXTES_COMPOSITEUR.placeholder}
          aria-label={TEXTES_COMPOSITEUR.libelle}
          aria-describedby={decrit}
          aria-invalid={montrerErreur || undefined}
          className="input block min-w-0 flex-1 resize-none bg-transparent px-2 py-[10px] text-ink outline-none placeholder:text-ink-muted"
        />
        {/* Un seul bouton : le Stop prend la place de l'envoi (même élément, même taille de 44 px, le focus ne se perd pas). */}
        <button
          ref={boutonAction}
          type={arret ? "button" : "submit"}
          aria-label={arret ? TEXTES_PANNES.arreter : TEXTES_COMPOSITEUR.envoyer}
          aria-disabled={(!arret && bloque) || rebond || undefined}
          onClick={surClicBouton}
          className={cn(buttonVariants({ variant: "primary", size: "icon" }), "shrink-0", arret && "border-accent-ink")}
        >
          {arret ? <Square aria-hidden="true" className="size-4 fill-current" /> : <ArrowUp aria-hidden="true" className="size-5" />}
        </button>
      </div>

      {/* Compteur visible, sans annonce à chaque frappe ; la région d'état en tête de formulaire n'annonce
          qu'une fois le franchissement de 80 % de la limite (au-delà de la limite, l'alerte prend le relais). */}
      {aCompteur && (
        <p id={idCompteur} className="meta flex items-center gap-2 text-warning tabular-nums">
          <TriangleAlert aria-hidden="true" className="size-4 shrink-0" />
          <span>{TEXTES_COMPOSITEUR.compteurLibelle}</span>
          <span>{texteCompteur(longueur, limiteQuestion)}</span>
        </p>
      )}
      {montrerErreur && (
        <p id={idErreur} role="alert" className="body flex items-start gap-2 text-ink">
          <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-warning" />
          {/* Refus du serveur sous la limite locale (long message qui n'est pas un exercice) : le refus d'une question. */}
          {texteTropLong(tropLong ? limiteQuestion : LONGUEUR_MAX_QUESTION)}
        </p>
      )}
      <p id={idNote} className="meta text-ink-muted">
        {TEXTES_COMPOSITEUR.note}
      </p>
    </form>
  );
}
