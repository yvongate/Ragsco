"use client";

import { useContext, useEffect, useRef, useState } from "react";
import { Check, Copy, RefreshCw, ThumbsDown, ThumbsUp, type LucideIcon } from "lucide-react";
import { ContexteToastCopie, copierDansLePressePapiers } from "@/components/chat/markdown";
import { Toast } from "@/components/documents/toast";
import { ErreurApi } from "@/lib/api/client";
import { decouperReponse } from "@/lib/complement";
import { TEXTES_ACTIONS, TEXTES_REPONSE, messagePourCode } from "@/lib/messages";
import { evaluerMessage, type Evaluation } from "@/lib/sessions/api";
import { reecrireTexteBrut } from "@/lib/sources/citations";
import { cn } from "@/lib/utils";

/** Durée pendant laquelle l'icône de copie est remplacée par une coche. */
export const DUREE_COCHE_MS = 1500;
const AUCUN_NUMERO: ReadonlySet<number> = new Set();

/**
 * Texte Markdown copié : le texte de la Réponse sans les marqueurs de citation `[n]` (mêmes règles de
 * reconnaissance que l'affichage : jamais dans du code, `[0, 1]`, `[2024]`, `tab[1]` restent intacts). Avec un
 * complément (story 9.3) : partie cours, ligne vide, titre et mention du bloc, puis le complément ; jamais le marqueur.
 */
export function texteACopier(texte: string): string {
  const parties = decouperReponse(texte);
  const cours = reecrireTexteBrut(parties.cours, AUCUN_NUMERO).trim();
  if (parties.complement === "") return cours;
  const bloc = `${TEXTES_REPONSE.horsCoursTitre}
${TEXTES_REPONSE.horsCoursMention}

${parties.complement}`;
  return cours === "" ? bloc : `${cours}

${bloc}`;
}

// Bouton icône de 44 px, `ink-muted` ; infobulle CSS (pseudo-élément) au survol ET au focus clavier, jamais la
// seule information (le nom accessible est l'`aria-label`). `cote` : ancrage de l'infobulle (pas de débordement à 320 px).
// WCAG 1.4.13 : survolable (le pseudo-élément fait partie du bouton, sans écart : bordure transparente), persistante,
// fermée par Échap tant que le survol ou le focus continue (`ferme`). Le variant `hover:` de Tailwind 4 n'agit que
// sous `(hover: hover)` : aucune infobulle collée après un appui tactile.
const BOUTON =
  "relative inline-flex min-h-touch min-w-touch items-center justify-center rounded-md text-ink-muted outline-none " +
  "hover:bg-accent-soft hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring " +
  "after:absolute after:bottom-full after:z-20 after:hidden after:rounded-md after:border-b-4 after:border-transparent after:bg-ink " +
  "after:bg-clip-padding after:px-3 after:py-1 after:text-[14px] after:leading-5 after:whitespace-nowrap after:text-bg after:content-[attr(data-infobulle)]";
const INFOBULLE_VISIBLE = "hover:after:block focus-visible:after:block";

function BoutonAction({
  nom,
  Icone,
  surClic,
  cote = "gauche",
  presse,
  actif,
  focusInitial,
}: {
  nom: string;
  Icone: LucideIcon;
  surClic: () => void;
  cote?: "gauche" | "droite";
  presse?: boolean;
  /** Pouce choisi : accent. */
  actif?: boolean;
  /** Reçoit le focus au montage (retour du focus après une régénération). */
  focusInitial?: () => void;
}) {
  const [ferme, setFerme] = useState(false);
  const [survole, setSurvole] = useState(false); // survol ou focus en cours
  const interne = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (focusInitial) {
      interne.current?.focus();
      focusInitial();
    }
    // Au montage seulement.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    if (!survole || ferme) return;
    const surTouche = (e: KeyboardEvent) => {
      if (e.key === "Escape") setFerme(true);
    };
    document.addEventListener("keydown", surTouche);
    return () => document.removeEventListener("keydown", surTouche);
  }, [survole, ferme]);
  const reinitialiser = () => {
    setSurvole(false);
    setFerme(false);
  };
  return (
    <button
      ref={interne}
      type="button"
      aria-label={nom}
      data-infobulle={nom}
      aria-pressed={presse}
      onClick={surClic}
      onMouseEnter={() => setSurvole(true)}
      onMouseLeave={reinitialiser}
      onFocus={() => setSurvole(true)}
      onBlur={reinitialiser}
      className={cn(
        BOUTON,
        !ferme && INFOBULLE_VISIBLE,
        cote === "gauche" ? "after:left-0" : "after:right-0",
        actif && "bg-accent-soft text-accent-ink hover:text-accent-ink",
      )}
    >
      <Icone aria-hidden="true" className="size-5 shrink-0 [stroke-width:1.75]" />
    </button>
  );
}

export interface PropsActionsReponse {
  sessionId: string;
  /** Réponse évaluée et copiée. */
  messageId: string;
  /** Markdown de la Réponse (avec ses marqueurs `[n]`). */
  texte: string;
  /** Réponse `ok` avec du contenu : « Copier » et les pouces sont proposés. */
  complete: boolean;
  evaluationInitiale?: Evaluation | null;
  /** Message de la Session à régénérer (le dernier) ; nul : « Régénérer » absent (pas la dernière Réponse). */
  cibleRegeneration: string | null;
  /** Lance la régénération ; `ok: false` (flux déjà en cours…) : le message du code est annoncé et le focus reste sur le bouton. */
  surRegenerer: (cible: string) => { ok: true } | { ok: false; code: string };
  /** Évaluation affichée (optimiste ou rétablie) : le parent la retient, la rangée étant démontée pendant une génération. */
  surEvaluation?: (messageId: string, evaluation: Evaluation | null) => void;
  /** `404` ou `409` sur l'évaluation : l'écran est périmé, la conversation doit être relue. */
  surEchecConnu?: () => void;
  /** Le premier bouton reçoit le focus au montage (nouvelle Réponse après « Régénérer »). */
  prendreFocus?: boolean;
  surFocusPris?: () => void;
}

/**
 * Rangée d'actions sous une Réponse (story 3.12) : copier, régénérer, pouces utile / peu utile. Visible en
 * permanence (jamais seulement au survol) ; à monter seulement hors génération. À remonter avec `key` = identifiant
 * du message : l'évaluation d'une nouvelle Réponse repart de zéro.
 */
export function ActionsReponse({
  sessionId,
  messageId,
  texte,
  complete,
  evaluationInitiale = null,
  cibleRegeneration,
  surRegenerer,
  surEvaluation,
  surEchecConnu,
  prendreFocus = false,
  surFocusPris,
}: PropsActionsReponse) {
  const annoncer = useContext(ContexteToastCopie);
  // Repli sans région partagée (rendu isolé) : toast local.
  const [local, setLocal] = useState<{ message: string; id: number } | null>(null);
  const dire = (message: string) => {
    if (annoncer) annoncer(message);
    else setLocal((p) => ({ message, id: (p?.id ?? 0) + 1 }));
  };

  // --- Copier
  const groupe = useRef<HTMLDivElement>(null);
  const [copie, setCopie] = useState(false);
  const minuteur = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (minuteur.current !== null) clearTimeout(minuteur.current);
    },
    [],
  );
  const copier = async () => {
    const aCopier = texteACopier(texte);
    // Rien à copier : jamais de « Copié » pour une chaîne vide.
    const ok = aCopier !== "" && (await copierDansLePressePapiers(aCopier));
    if (ok) {
      dire(TEXTES_ACTIONS.copie);
      setCopie(true);
      if (minuteur.current !== null) clearTimeout(minuteur.current);
      minuteur.current = setTimeout(() => {
        minuteur.current = null;
        setCopie(false);
      }, DUREE_COCHE_MS);
      return;
    }
    // Repli : le texte de la Réponse est sélectionné (copie à la main) ; le focus reste sur le bouton.
    const article = groupe.current?.closest("article");
    const zone = article?.querySelector("[data-texte-reponse]");
    const complement = article?.querySelector("[data-bloc-hors-cours]");
    const selection = typeof window.getSelection === "function" ? window.getSelection() : null;
    if (zone && selection) {
      const plage = document.createRange();
      plage.selectNodeContents(zone);
      // Avec un complément, la sélection va jusqu'à la fin du bloc, titre et mention compris.
      if (complement) plage.setEnd(complement, complement.childNodes.length);
      selection.removeAllRanges();
      selection.addRange(plage);
    }
    dire(TEXTES_ACTIONS.copieImpossible);
  };

  // --- Pouces : état optimiste, requêtes sérialisées (la dernière valeur gagne), retour à la valeur confirmée si échec.
  const [evaluation, setEvaluation] = useState<Evaluation | null>(evaluationInitiale);
  const voulue = useRef<Evaluation | null>(evaluationInitiale);
  const confirmee = useRef<Evaluation | null>(evaluationInitiale);
  const dernierAppel = useRef(0);
  const file = useRef<Promise<void>>(Promise.resolve());
  const basculer = (valeur: Evaluation) => {
    const suivante = voulue.current === valeur ? null : valeur;
    voulue.current = suivante;
    setEvaluation(suivante);
    surEvaluation?.(messageId, suivante);
    const numero = ++dernierAppel.current;
    file.current = file.current.then(async () => {
      try {
        await evaluerMessage(sessionId, messageId, suivante);
        confirmee.current = suivante;
      } catch (e) {
        // Une rafale : seule la dernière requête annule l'état affiché et annonce un échec (un seul toast).
        if (numero !== dernierAppel.current) return;
        voulue.current = confirmee.current;
        setEvaluation(confirmee.current);
        surEvaluation?.(messageId, confirmee.current);
        if (e instanceof ErreurApi && e.code === "CONNEXION_EXPIREE") return; // écran dédié
        const connu = e instanceof ErreurApi && (e.code === "MESSAGE_INTROUVABLE" || e.code === "REGENERATION_IMPOSSIBLE");
        dire(connu ? messagePourCode(e.code) : TEXTES_ACTIONS.evaluationEchec);
        if (connu) surEchecConnu?.();
      }
    });
  };

  if (!complete && cibleRegeneration === null) return null;
  return (
    <div ref={groupe} role="group" aria-label={TEXTES_ACTIONS.groupe} className="-ml-3 mt-2 flex flex-wrap items-center">
      {complete && (
        <BoutonAction
          nom={TEXTES_ACTIONS.copier}
          focusInitial={prendreFocus ? (surFocusPris ?? (() => {})) : undefined}
          Icone={copie ? Check : Copy}
          surClic={() => void copier()}
        />
      )}
      {cibleRegeneration !== null && (
        <BoutonAction
          nom={TEXTES_ACTIONS.regenerer}
          Icone={RefreshCw}
          focusInitial={prendreFocus && !complete ? (surFocusPris ?? (() => {})) : undefined}
          surClic={() => {
            const r = surRegenerer(cibleRegeneration);
            if (!r.ok) dire(messagePourCode(r.code));
          }}
        />
      )}
      {complete && (
        <>
          <BoutonAction
            nom={TEXTES_ACTIONS.utile}
            Icone={ThumbsUp}
            cote="droite"
            presse={evaluation === "positive"}
            actif={evaluation === "positive"}
            surClic={() => basculer("positive")}
          />
          <BoutonAction
            nom={TEXTES_ACTIONS.peuUtile}
            Icone={ThumbsDown}
            cote="droite"
            presse={evaluation === "negative"}
            actif={evaluation === "negative"}
            surClic={() => basculer("negative")}
          />
        </>
      )}
      {!annoncer && <Toast message={local?.message ?? null} identifiant={local?.id ?? 0} />}
    </div>
  );
}
