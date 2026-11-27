"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { ErreurApi } from "@/lib/api/client";
import { obtenirDocument, type DocumentDetail } from "@/lib/documents/api";
import { estUuid } from "@/lib/documents/format";
import {
  DELAIS_REESSAI_MS,
  DELAI_ACTUALISATION_MS,
  INTERVALLE_ACTUALISATION_MS,
} from "./use-liste-documents";

export type EtatDetail = "chargement" | "ok" | "introuvable" | "erreur";

const estActif = (d: DocumentDetail) => d.statut === "en_attente" || d.statut === "en_cours";
const delaiReessai = (echecs: number) => DELAIS_REESSAI_MS[Math.min(Math.max(echecs, 1), DELAIS_REESSAI_MS.length) - 1];

function abonnerVisibilite(rappel: () => void) {
  document.addEventListener("visibilitychange", rappel);
  return () => document.removeEventListener("visibilitychange", rappel);
}
const ongletVisible = () => document.visibilityState !== "hidden";

interface OptionsDetail {
  /** Appelé une fois quand le Document passe à `termine` pendant que la page est ouverte. */
  surTermine?: (document: DocumentDetail) => void;
}

// Détail d'un Document : chargement, puis interrogation toutes les 2 s tant que le Document est actif
// (même cadence que la liste : arrêt onglet caché, reprise immédiate, 3 s / 6 s / 15 s après un échec,
// une seule requête à la fois, réponses périmées ignorées, arrêt sur 401).
export function useDetailDocument(id: string, { surTermine }: OptionsDetail = {}) {
  const valide = estUuid(id);
  const [etat, setEtat] = useState<EtatDetail>(valide ? "chargement" : "introuvable");
  const [document, setDocument] = useState<DocumentDetail | null>(null);
  const [codeErreur, setCodeErreur] = useState("ERREUR_INCONNUE");
  const [actualisationEchouee, setActualisationEchouee] = useState(false);
  const [essai, setEssai] = useState(0);
  const [expire, setExpire] = useState(false); // 401 : le client d'API gère la reconnexion, plus d'interrogation
  const [suspendu, setSuspendu] = useState(false); // suppression lancée : plus d'interrogation (un 404 serait trompeur)
  const suspenduRef = useRef(false);
  const onglet = useSyncExternalStore(abonnerVisibilite, ongletVisible, () => true);
  const docRef = useRef<DocumentDetail | null>(null);
  const version = useRef(0); // incrémentée à chaque écriture de la fiche (réponse d'action ou d'actualisation)
  const echecs = useRef(0);
  const etaitCache = useRef(false);
  const surTermineRef = useRef(surTermine);
  useEffect(() => {
    surTermineRef.current = surTermine;
  });

  const appliquer = useCallback((nouveau: DocumentDetail, depuisServeur: boolean) => {
    const avant = docRef.current;
    docRef.current = nouveau;
    version.current++;
    setDocument(nouveau);
    setEtat("ok");
    if (depuisServeur && avant && estActif(avant) && nouveau.statut === "termine") surTermineRef.current?.(nouveau);
  }, []);

  // Chargement initial (et « Réessayer »).
  useEffect(() => {
    if (!valide) return;
    const c = new AbortController();
    obtenirDocument(id, { signal: c.signal }).then(
      (d) => {
        if (c.signal.aborted) return;
        echecs.current = 0;
        appliquer(d, false);
      },
      (e: unknown) => {
        if (c.signal.aborted) return;
        if (e instanceof ErreurApi && e.code === "DOCUMENT_INTROUVABLE") setEtat("introuvable");
        else {
          setCodeErreur(e instanceof ErreurApi ? e.code : "ERREUR_INCONNUE");
          setEtat("erreur");
        }
      },
    );
    return () => c.abort();
  }, [id, valide, essai, appliquer]);

  // Une requête fraîche (après une action ou un refus) : une réponse périmée est ignorée.
  const enVol = useRef<AbortController | null>(null);
  const recharger = useCallback(async () => {
    if (!valide || suspenduRef.current) return;
    enVol.current?.abort();
    const c = new AbortController();
    enVol.current = c;
    const v = version.current;
    try {
      const d = await obtenirDocument(id, { signal: c.signal, sansRejeu: true });
      if (c.signal.aborted || v !== version.current) return;
      echecs.current = 0;
      setActualisationEchouee(false);
      appliquer(d, true);
    } catch (e) {
      if (c.signal.aborted) return;
      if (e instanceof ErreurApi && e.code === "DOCUMENT_INTROUVABLE") {
        docRef.current = null;
        setDocument(null);
        setEtat("introuvable");
      } else if (e instanceof ErreurApi && e.status === 401) {
        setExpire(true);
      } else {
        // Échec signalé par le bandeau ; l'interrogation reprend avec la cadence 3/6/15 s.
        echecs.current++;
        setActualisationEchouee(true);
      }
    } finally {
      if (enVol.current === c) enVol.current = null;
    }
  }, [id, valide, appliquer]);

  useEffect(() => () => enVol.current?.abort(), []);

  const actif = etat === "ok" && document !== null && estActif(document);
  // Après un échec de relecture, l'interrogation continue même si le Document n'est plus actif.
  const interroger = !expire && !suspendu && (actif || (etat === "ok" && actualisationEchouee));

  useEffect(() => {
    if (!interroger) return;
    if (!onglet) {
      etaitCache.current = true;
      return;
    }
    let arrete = false;
    let minuteur: ReturnType<typeof setTimeout> | undefined;
    const c = new AbortController();
    const planifier = (delai: number) => {
      minuteur = setTimeout(() => void tour(), delai);
    };
    const tour = async () => {
      const v = version.current;
      const ci = new AbortController();
      let depasse = false;
      const surAbandon = () => ci.abort();
      c.signal.addEventListener("abort", surAbandon, { once: true });
      const delai = setTimeout(() => {
        depasse = true;
        ci.abort();
      }, DELAI_ACTUALISATION_MS);
      try {
        const d = await obtenirDocument(id, { signal: ci.signal, sansRejeu: true });
        if (arrete) return;
        if (v === version.current) appliquer(d, true);
        echecs.current = 0;
        setActualisationEchouee(false);
        planifier(INTERVALLE_ACTUALISATION_MS);
      } catch (e) {
        if (arrete || (c.signal.aborted && !depasse)) return;
        if (e instanceof ErreurApi && e.code === "DOCUMENT_INTROUVABLE") {
          docRef.current = null;
          setDocument(null);
          setEtat("introuvable");
          return;
        }
        if (e instanceof ErreurApi && e.status === 401) {
          setExpire(true); // écran de connexion expirée déjà affiché par le client d'API
          return;
        }
        echecs.current++;
        setActualisationEchouee(true);
        planifier(delaiReessai(echecs.current));
      } finally {
        clearTimeout(delai);
        c.signal.removeEventListener("abort", surAbandon);
      }
    };
    const delaiInitial = etaitCache.current
      ? 0
      : echecs.current > 0
        ? delaiReessai(echecs.current)
        : INTERVALLE_ACTUALISATION_MS;
    etaitCache.current = false;
    planifier(delaiInitial);
    return () => {
      arrete = true;
      clearTimeout(minuteur);
      c.abort();
    };
  }, [interroger, onglet, id, appliquer]);

  /** Suppression lancée (`true`) ou échouée (`false`) : suspend ou reprend l'interrogation. */
  const suspendre = useCallback((valeur: boolean) => {
    suspenduRef.current = valeur;
    if (valeur) enVol.current?.abort();
    setSuspendu(valeur);
  }, []);

  const reessayer = useCallback(() => {
    setEtat("chargement");
    setEssai((n) => n + 1);
  }, []);

  /** Fiche renvoyée par une action (modification, décision sur un passage) : remplace l'état local. */
  const remplacer = useCallback((d: DocumentDetail) => appliquer(d, false), [appliquer]);

  return { etat, document, codeErreur, actualisationEchouee: actualisationEchouee && !expire, recharger, remplacer, reessayer, suspendre };
}
