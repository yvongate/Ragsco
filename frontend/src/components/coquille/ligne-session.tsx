"use client";

import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import Link from "next/link";
import { EllipsisVertical, Pencil, Trash2, TriangleAlert } from "lucide-react";
import { echapIgnore, useCouche } from "@/lib/couches";
import { TEXTES_LISTE_SESSIONS } from "@/lib/messages";
import type { SessionResume } from "@/lib/sessions/api";
import { renommerSession } from "@/lib/sessions/renommage";
import { titreVisible } from "@/lib/sessions/titre";
import { cn } from "@/lib/utils";
import { DialogueSuppressionSession } from "./suppression-session";

const LONGUEUR_TITRE_MAX = 80;
const ENTREES = '[role="menuitem"]';
// Bouton « … » masqué au repos seulement avec un pointeur précis et survolable (souris) : visible au survol de la ligne et
// au focus clavier ; toujours visible ailleurs (tactile).
const MASQUE_AU_REPOS =
  "[@media(hover:hover)_and_(pointer:fine)]:opacity-0 [@media(hover:hover)_and_(pointer:fine)]:group-hover:opacity-100 [@media(hover:hover)_and_(pointer:fine)]:group-focus-within:opacity-100 [@media(hover:hover)_and_(pointer:fine)]:aria-expanded:opacity-100";

/** Même normalisation que le serveur : espaces de bord retirés, retours à la ligne et espaces multiples réduits à un. */
export function normaliserTitre(valeur: string): string {
  return valeur.replace(/\s+/g, " ").trim();
}

type Edition = { valeur: string; erreur: "vide" | "echec" | null };

function MenuSession({
  boutonRef,
  surRenommer,
  surSupprimer,
}: {
  boutonRef: React.RefObject<HTMLButtonElement | null>;
  surRenommer: () => void;
  surSupprimer: () => void;
}) {
  const [ouvert, setOuvert] = useState(false);
  const estSommet = useCouche(ouvert); // menu ouvert : Échap le ferme avant toute autre couche (UX-DR66)
  const racine = useRef<HTMLDivElement>(null);
  const menu = useRef<HTMLDivElement>(null);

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
    if (e.key === "Escape") {
      if (!ouvert || e.nativeEvent.isComposing || e.keyCode === 229 || !estSommet()) return;
      e.stopPropagation();
      e.preventDefault();
      setOuvert(false);
      boutonRef.current?.focus();
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!ouvert) setOuvert(true);
      else menu.current?.querySelector<HTMLElement>(ENTREES)?.focus();
    } else if (e.key === "Tab" && ouvert) {
      setOuvert(false);
      boutonRef.current?.focus();
    }
  };

  return (
    <div ref={racine} className="relative shrink-0" onKeyDown={surTouche}>
      <button
        ref={boutonRef}
        type="button"
        aria-haspopup="menu"
        aria-expanded={ouvert}
        aria-label={TEXTES_LISTE_SESSIONS.actionsSession}
        data-testid="actions-session"
        onClick={() => setOuvert((o) => !o)}
        className={cn(
          "flex size-touch items-center justify-center rounded-md text-ink-muted outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring",
          MASQUE_AU_REPOS,
        )}
      >
        <EllipsisVertical aria-hidden="true" className="size-4" />
      </button>
      {ouvert && (
        <div
          ref={menu}
          role="menu"
          aria-label={TEXTES_LISTE_SESSIONS.actionsSession}
          className="elev-2 absolute right-0 top-full z-50 mt-1 min-w-40 rounded-md border border-border bg-surface-raised p-1"
        >
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setOuvert(false);
              surRenommer();
            }}
            className="flex min-h-touch w-full items-center gap-3 rounded-md px-3 body text-ink outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
          >
            <Pencil aria-hidden="true" className="size-4 shrink-0 text-ink-muted" />
            {TEXTES_LISTE_SESSIONS.renommer}
          </button>
          <button
            type="button"
            role="menuitem"
            onClick={() => {
              setOuvert(false);
              surSupprimer();
            }}
            className="flex min-h-touch w-full items-center gap-3 rounded-md px-3 body text-danger outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
          >
            <Trash2 aria-hidden="true" className="size-4 shrink-0 text-danger" />
            {TEXTES_LISTE_SESSIONS.supprimer}
          </button>
        </div>
      )}
    </div>
  );
}

function ChampRenommage({
  titreActuel,
  edition,
  surValider,
  surAnnuler,
}: {
  titreActuel: string;
  edition: Edition;
  /** `viaBlur` : validation par perte de focus (le focus ne revient pas au bouton). */
  surValider: (titre: string, viaBlur: boolean) => void;
  surAnnuler: (viaBlur: boolean) => void;
}) {
  const [valeur, setValeur] = useState(edition.valeur);
  const [erreur, setErreur] = useState<Edition["erreur"]>(edition.erreur);
  const estSommet = useCouche(true);
  const champ = useRef<HTMLInputElement>(null);
  const termine = useRef(false);
  const idErreur = useId();

  useEffect(() => {
    champ.current?.focus();
    champ.current?.select();
  }, []);

  const valider = (viaBlur: boolean) => {
    if (termine.current) return;
    const propre = normaliserTitre(valeur);
    if (propre === "") {
      if (viaBlur) {
        termine.current = true;
        surAnnuler(true);
      } else {
        setErreur("vide"); // le champ reste ouvert
      }
      return;
    }
    termine.current = true;
    // Après un échec, un blur sans modification annule (pas de nouvel envoi automatique : seule Entrée réessaie).
    if (viaBlur && edition.erreur === "echec" && propre === normaliserTitre(edition.valeur)) surAnnuler(true);
    else if (propre === normaliserTitre(titreActuel) && edition.erreur !== "echec") surAnnuler(viaBlur);
    else surValider(propre, viaBlur);
  };

  const surTouche = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter") {
      if (e.nativeEvent.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      valider(false);
    } else if (e.key === "Escape") {
      if (echapIgnore(e.nativeEvent) || !estSommet() || termine.current) return;
      e.preventDefault();
      e.stopPropagation();
      termine.current = true;
      surAnnuler(false);
    }
  };

  return (
    <div className="flex min-w-0 flex-1 flex-col">
      <div className="flex min-h-touch items-center px-1">
        <input
          ref={champ}
          type="text"
          value={valeur}
          maxLength={LONGUEUR_TITRE_MAX}
          aria-label={TEXTES_LISTE_SESSIONS.champTitre}
          aria-invalid={erreur !== null || undefined}
          aria-describedby={erreur !== null ? idErreur : undefined}
          autoComplete="off"
          spellCheck={false}
          onChange={(e) => {
            setValeur(e.target.value);
            if (erreur === "vide") setErreur(null);
          }}
          onKeyDown={surTouche}
          onBlur={() => valider(true)}
          className="body h-9 min-w-0 flex-1 rounded-md border-2 border-accent-vis bg-bg px-2 text-ink outline-none"
        />
      </div>
      {erreur !== null && (
        <p id={idErreur} role="alert" className="meta flex items-start gap-2 px-2 pb-1 text-ink-muted">
          <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-warning" />
          <span>{erreur === "vide" ? TEXTES_LISTE_SESSIONS.titreVide : TEXTES_LISTE_SESSIONS.titreEchec}</span>
        </p>
      )}
    </div>
  );
}

/** Ligne de la liste (story 4.1) avec son menu « … » et le renommage en ligne (story 4.5). */
export function LigneSession({
  session,
  active,
  onChoisir,
}: {
  session: SessionResume;
  active: boolean;
  onChoisir?: () => void;
}) {
  const ref = useRef<HTMLAnchorElement>(null);
  const bouton = useRef<HTMLButtonElement>(null);
  const montee = useRef(true);
  const [edition, setEdition] = useState<Edition | null>(null);
  const [suppression, setSuppression] = useState(false);
  useEffect(() => {
    montee.current = true;
    return () => {
      montee.current = false;
    };
  }, []);
  // La session ouverte défile dans la vue si elle est hors écran (chargement de la liste, changement de session).
  useEffect(() => {
    if (active && typeof ref.current?.scrollIntoView === "function") ref.current.scrollIntoView({ block: "nearest" });
  }, [active]);
  const titre = titreVisible(session.titre) ? session.titre : TEXTES_LISTE_SESSIONS.sansTitre;

  const valider = (propre: string, viaBlur: boolean) => {
    setEdition(null);
    if (!viaBlur) setTimeout(() => bouton.current?.focus(), 0);
    void renommerSession(session.id, propre).then((r) => {
      // Échec (5xx, réseau, 422) : le titre précédent est déjà restauré, le champ se rouvre avec la saisie.
      if (!r.ok && r.raison === "echec" && montee.current) setEdition({ valeur: propre, erreur: "echec" });
    });
  };
  const annuler = (viaBlur: boolean) => {
    setEdition(null);
    if (!viaBlur) setTimeout(() => bouton.current?.focus(), 0);
  };

  return (
    <div className="group relative flex items-center gap-2" data-testid="ligne-session">
      {edition ? (
        <ChampRenommage
          key={edition.erreur ?? "saisie"}
          titreActuel={session.titre ?? ""}
          edition={edition}
          surValider={valider}
          surAnnuler={annuler}
        />
      ) : (
        <>
          <Link
            ref={ref}
            href={`/session/${encodeURIComponent(session.id)}`}
            aria-current={active ? "page" : undefined}
            onClick={onChoisir}
            title={titre}
            data-testid="session-row"
            className={cn(
              "relative flex min-h-touch min-w-0 flex-1 items-center rounded-md px-3 body text-ink outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring",
              active && "bg-accent-soft font-medium before:absolute before:inset-y-2 before:left-0 before:w-0.5 before:bg-accent-vis",
            )}
          >
            <span className="min-w-0 flex-1 truncate">{titre}</span>
          </Link>
          <MenuSession
            boutonRef={bouton}
            surRenommer={() => setEdition({ valeur: session.titre ?? "", erreur: null })}
            surSupprimer={() => setSuppression(true)}
          />
        </>
      )}
      {suppression && (
        <DialogueSuppressionSession
          sessionId={session.id}
          active={active}
          declencheur={bouton}
          surFermer={() => setSuppression(false)}
          surSupprimee={onChoisir}
        />
      )}
    </div>
  );
}
