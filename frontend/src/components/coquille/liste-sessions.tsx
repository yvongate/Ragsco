"use client";

import { useEffect, useId, useSyncExternalStore } from "react";
import { usePathname } from "next/navigation";
import { TriangleAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ErreurApi } from "@/lib/api/client";
import { TEXTES_LISTE_SESSIONS, annonceResultats } from "@/lib/messages";
import type { SessionResume } from "@/lib/sessions/api";
import { grouperParDate } from "@/lib/sessions/groupes";
import {
  abonnerListe,
  chargerPlus,
  initialiserListe,
  lireEtatListe,
  rechargerListe,
} from "@/lib/sessions/liste";
import {
  abonnerRecherche,
  chargerPlusRecherche,
  effacerRecherche,
  lireEtatRecherche,
  reessayerRecherche,
} from "@/lib/sessions/recherche";
import { cn } from "@/lib/utils";
import { ChampRecherche } from "./champ-recherche";
import { LigneSession } from "./ligne-session";

const CODES_ACCES = new Set(["ACCES_REFUSE", "COMPTE_DESACTIVE", "EMAIL_ABSENT"]);
const INITIAL = lireEtatListe();
const INITIAL_RECHERCHE = lireEtatRecherche();

function Squelette({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cn("pulse-lent rounded-md bg-border", className)} />;
}

/** Identifiant de la session ouverte (`/session/{id}`), nul ailleurs. */
export function sessionOuverte(chemin: string): string | null {
  const m = /^\/session\/([^/]+)\/?$/.exec(chemin);
  return m ? decodeURIComponent(m[1]) : null;
}

function Avertissement({ texte, onReessayer }: { texte: string; onReessayer?: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-start gap-2 px-3">
      <p className="meta flex items-start gap-2 text-ink-muted">
        <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-warning" />
        <span>{texte}</span>
      </p>
      {onReessayer && (
        <Button variant="secondary" onClick={onReessayer}>
          {TEXTES_LISTE_SESSIONS.reessayer}
        </Button>
      )}
    </div>
  );
}

function Groupes({
  items,
  active,
  prefixe,
  onChoisir,
}: {
  items: readonly SessionResume[];
  active: string | null;
  prefixe: string;
  onChoisir?: () => void;
}) {
  return (
    <>
      {grouperParDate(items, new Date()).map((groupe) => {
        const idTitre = `${prefixe}-${groupe.cle}`;
        return (
          <section key={groupe.cle} aria-labelledby={idTitre} className="flex flex-col gap-1">
            <h2 id={idTitre} className="meta px-3 text-ink-muted">
              {TEXTES_LISTE_SESSIONS.groupes[groupe.cle]}
            </h2>
            <ul className="flex flex-col gap-0.5">
              {groupe.sessions.map((session) => (
                <li key={session.id}>
                  <LigneSession session={session} active={session.id === active} onChoisir={onChoisir} />
                </li>
              ))}
            </ul>
          </section>
        );
      })}
    </>
  );
}

function AfficherPlus({ plus, surClic }: { plus: "repos" | "chargement" | "erreur"; surClic: () => void }) {
  return (
    <div className="flex flex-col gap-2">
      <Button variant="secondary" onClick={surClic} disabled={plus === "chargement"} className="w-full">
        {plus === "chargement" ? TEXTES_LISTE_SESSIONS.chargementPlus : TEXTES_LISTE_SESSIONS.afficherPlus}
      </Button>
      {plus === "erreur" && <Avertissement texte={TEXTES_LISTE_SESSIONS.erreurPlus} onReessayer={surClic} />}
    </div>
  );
}

function Squelettes({ libelle }: { libelle: string }) {
  return (
    <div role="status" aria-label={libelle} className="flex flex-col gap-2">
      <Squelette className="h-11" />
      <Squelette className="h-11" />
      <Squelette className="h-11" />
    </div>
  );
}

/**
 * Sessions de l'Étudiant dans la barre latérale (story 4.1) : champ de recherche (story 4.6), squelettes, état vide,
 * erreur avec « Réessayer », groupes par date (jours locaux), ligne active, « Afficher plus de sessions ». `surAcces`
 * reçoit un refus `403` (écrans 1.5/1.6) ; `401` est déjà traité par le client d'API. `onChoisir` : choix d'une session
 * (ferme le tiroir mobile).
 */
export function ListeSessions({
  proprietaire,
  surAcces,
  onChoisir,
}: {
  proprietaire: string;
  surAcces?: (e: unknown) => void;
  onChoisir?: () => void;
}) {
  const etat = useSyncExternalStore(abonnerListe, lireEtatListe, () => INITIAL);
  const recherche = useSyncExternalStore(abonnerRecherche, lireEtatRecherche, () => INITIAL_RECHERCHE);
  const ouverte = sessionOuverte(usePathname() ?? "");
  const active = ouverte !== null && etat.introuvables.includes(ouverte) ? null : ouverte; // session déclarée introuvable : aucune ligne active
  const prefixe = useId(); // barre et tiroir peuvent coexister : identifiants distincts

  useEffect(() => {
    initialiserListe(proprietaire);
  }, [proprietaire]);

  const refus = etat.statut === "erreur" && etat.erreur instanceof ErreurApi && CODES_ACCES.has(etat.erreur.code);
  useEffect(() => {
    if (refus) surAcces?.(etat.erreur);
  }, [refus, etat.erreur, surAcces]);

  // Avant le premier rendu de l'effet (ou autre propriétaire) : squelettes, jamais l'état vide d'un autre compte.
  const chargement = etat.proprietaire !== proprietaire || etat.statut === "initial" || etat.statut === "chargement";

  if (chargement) {
    return <Squelettes libelle={TEXTES_LISTE_SESSIONS.chargement} />;
  }
  if (etat.statut === "erreur") {
    return <Avertissement texte={TEXTES_LISTE_SESSIONS.erreur} onReessayer={rechargerListe} />;
  }

  const champ = <ChampRecherche valeur={recherche.champ} />;
  // Nombre de résultats annoncé une fois (région polie, texte stable pendant « Afficher plus »).
  const annonce = (
    <div aria-live="polite" className="sr-only" data-testid="annonce-recherche">
      {recherche.statut === "ok" && recherche.resume ? annonceResultats(recherche.resume.nombre, recherche.resume.plus) : ""}
    </div>
  );

  // Recherche lancée, réponse attendue : squelettes à la place de la liste.
  if (recherche.statut === "chargement") {
    return (
      <div className="flex flex-col gap-4">
        {champ}
        {annonce}
        <Squelettes libelle={TEXTES_LISTE_SESSIONS.chargementRecherche} />
      </div>
    );
  }

  // Résultats : même regroupement par date que la liste, ligne active signalée, « Afficher plus » avec la recherche.
  if (recherche.statut === "ok" && recherche.items !== null) {
    return (
      <div className="flex flex-col gap-4">
        {champ}
        {annonce}
        {recherche.items.length === 0 ? (
          <div className="flex flex-col items-start gap-2 px-3">
            <p className="meta text-ink-muted">{TEXTES_LISTE_SESSIONS.aucunResultat}</p>
            <button
              type="button"
              onClick={effacerRecherche}
              className="meta min-h-touch rounded-md text-accent-ink underline outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
            >
              {TEXTES_LISTE_SESSIONS.effacerRecherche}
            </button>
          </div>
        ) : (
          <>
            <Groupes items={recherche.items} active={active} prefixe={prefixe} onChoisir={onChoisir} />
            {recherche.suivant !== null && (
              <AfficherPlus plus={recherche.plus} surClic={() => void chargerPlusRecherche()} />
            )}
          </>
        )}
      </div>
    );
  }

  // Liste complète ; une recherche en erreur affiche son message avec « Réessayer » et garde cette liste.
  return (
    <div className="flex flex-col gap-4">
      {champ}
      {annonce}
      {recherche.statut === "erreur" && (
        <Avertissement
          texte={recherche.invalide ? TEXTES_LISTE_SESSIONS.rechercheInvalide : TEXTES_LISTE_SESSIONS.rechercheErreur}
          onReessayer={recherche.invalide ? undefined : reessayerRecherche}
        />
      )}
      {etat.items.length === 0 ? (
        // « Vos sessions apparaîtront ici. » : aucune session ET aucune recherche en cours (délai de 300 ms compris).
        recherche.champ.trim() === "" && <p className="meta px-3 text-ink-muted">{TEXTES_LISTE_SESSIONS.vide}</p>
      ) : (
        <>
          <Groupes items={etat.items} active={active} prefixe={prefixe} onChoisir={onChoisir} />
          {etat.suivant !== null && <AfficherPlus plus={etat.plus} surClic={() => void chargerPlus()} />}
        </>
      )}
    </div>
  );
}
