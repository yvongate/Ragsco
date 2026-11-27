"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ErreurApi } from "@/lib/api/client";
import {
  listerEtudiants,
  type CompteEtudiant,
  type SensTri,
  type TriEtudiants,
} from "@/lib/etudiants/api";

export const DELAI_RECHERCHE_MS = 300;

export type EtatListe = "chargement" | "ok" | "erreur";

const SENS_PAR_DEFAUT: Record<TriEtudiants, SensTri> = { derniere_connexion: "desc", adresse: "asc" };

interface Resultat {
  cle: string;
  etat: "ok" | "erreur";
  items: CompteEtudiant[];
  curseur: string | null;
  code: string;
}

interface Suite {
  cle: string;
  enCours: boolean;
  echec: boolean;
}

// Liste des comptes : tri, recherche (anti-rebond, relancée côté serveur), pagination par curseur opaque (rendu tel quel).
// Chaque chargement porte une annulation : la réponse d'une requête périmée est ignorée. Aucun sondage : l'état d'un compte
// ne change que par l'action de l'Administrateur (la ligne renvoyée par le serveur remplace l'ancienne).
export function useListeEtudiants() {
  const [tri, setTri] = useState<TriEtudiants>("derniere_connexion");
  const [sens, setSens] = useState<SensTri>("desc");
  const [q, setQ] = useState("");
  const [qApplique, setQApplique] = useState("");
  const [essai, setEssai] = useState(0);
  const [resultat, setResultat] = useState<Resultat | null>(null);
  const [suite, setSuite] = useState<Suite | null>(null);
  const numero = useRef(0);
  const controleur = useRef<AbortController | null>(null);

  const cle = `${tri}|${sens}|${qApplique}|${essai}`;
  const courant = resultat?.cle === cle ? resultat : null;
  // Tri ou recherche : l'ancienne liste reste affichée (aria-busy) ; les squelettes ne servent qu'au premier chargement.
  const rechargement = courant === null && resultat?.etat === "ok";
  const etat: EtatListe = courant?.etat ?? (rechargement ? "ok" : "chargement");
  const items = courant?.items ?? (rechargement && resultat ? resultat.items : []);
  const curseur = courant?.curseur ?? null;
  const codeErreur = courant?.code ?? "ERREUR_INCONNUE";
  const chargementPlus = suite?.cle === cle && suite.enCours;
  const echecPlus = suite?.cle === cle && suite.echec;

  // Anti-rebond de la recherche : la saisie est conservée, la requête part après une courte pause.
  useEffect(() => {
    if (q === qApplique) return;
    const minuteur = setTimeout(() => setQApplique(q), DELAI_RECHERCHE_MS);
    return () => clearTimeout(minuteur);
  }, [q, qApplique]);

  useEffect(() => {
    const mien = ++numero.current;
    controleur.current?.abort();
    const c = new AbortController();
    controleur.current = c;
    listerEtudiants({ tri, sens, q: qApplique, signal: c.signal }).then(
      (page) => {
        if (mien !== numero.current) return;
        setResultat({ cle, etat: "ok", items: page.items, curseur: page.next_cursor, code: "" });
      },
      (e: unknown) => {
        if (mien !== numero.current || c.signal.aborted) return;
        setResultat({ cle, etat: "erreur", items: [], curseur: null, code: e instanceof ErreurApi ? e.code : "ERREUR_INCONNUE" });
      },
    );
    return () => c.abort();
  }, [cle, tri, sens, qApplique]);

  const chargerPlus = useCallback(() => {
    if (!curseur || chargementPlus || etat !== "ok") return;
    const mien = numero.current;
    const c = controleur.current ?? new AbortController();
    setSuite({ cle, enCours: true, echec: false });
    listerEtudiants({ tri, sens, q: qApplique, curseur, signal: c.signal }).then(
      (page) => {
        if (mien !== numero.current) return;
        setResultat((r) => {
          if (!r || r.cle !== cle) return r;
          const connus = new Set(r.items.map((d) => d.id));
          return { ...r, items: [...r.items, ...page.items.filter((d) => !connus.has(d.id))], curseur: page.next_cursor };
        });
        setSuite({ cle, enCours: false, echec: false });
      },
      () => {
        if (mien !== numero.current) return;
        setSuite({ cle, enCours: false, echec: true });
      },
    );
  }, [cle, curseur, chargementPlus, etat, tri, sens, qApplique]);

  const trier = useCallback(
    (colonne: TriEtudiants) => {
      if (colonne === tri) setSens((s) => (s === "asc" ? "desc" : "asc"));
      else {
        setTri(colonne);
        setSens(SENS_PAR_DEFAUT[colonne]);
      }
    },
    [tri],
  );

  const effacerRecherche = useCallback(() => {
    setQ("");
    setQApplique("");
  }, []);

  const reessayer = useCallback(() => setEssai((n) => n + 1), []);

  /** La ligne renvoyée par le serveur remplace l'ancienne, sans rechargement ni changement d'ordre. */
  const remplacerLigne = useCallback(
    (compte: CompteEtudiant) => {
      setResultat((r) =>
        r && r.cle === cle ? { ...r, items: r.items.map((d) => (d.id === compte.id ? compte : d)) } : r,
      );
    },
    [cle],
  );

  return {
    tri,
    sens,
    q,
    setQ,
    qApplique,
    items,
    curseur,
    etat,
    codeErreur,
    rechargement,
    chargementPlus,
    echecPlus,
    chargerPlus,
    trier,
    effacerRecherche,
    reessayer,
    remplacerLigne,
  };
}
