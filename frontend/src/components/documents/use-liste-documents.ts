"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import { ErreurApi } from "@/lib/api/client";
import {
  listerDocuments,
  relancerIndexation,
  type DocumentListe,
  type SensTri,
  type TriDocuments,
} from "@/lib/documents/api";

export const DELAI_RECHERCHE_MS = 300;
export const INTERVALLE_ACTUALISATION_MS = 2_000;
// Tentatives après un échec d'actualisation : 3 s, 6 s, puis 15 s (et toujours 15 s ensuite).
export const DELAIS_REESSAI_MS = [3_000, 6_000, 15_000] as const;
// Borne de sécurité : 25 pages de 20 Documents parcourues par une actualisation.
const PAGES_MAX_ACTUALISATION = 25;

const estActif = (d: DocumentListe) => d.statut === "en_attente" || d.statut === "en_cours";

function abonnerVisibilite(rappel: () => void) {
  document.addEventListener("visibilitychange", rappel);
  return () => document.removeEventListener("visibilitychange", rappel);
}
const ongletVisible = () => document.visibilityState !== "hidden";

// Délai propre de chaque requête d'actualisation (en plus de l'abandon sur changement de vue).
export const DELAI_ACTUALISATION_MS = 10_000;

// ok : réponse appliquée ; ignoree : périmée ou abandonnée (rien ne change) ; echec : réseau, 503,
// délai ; expiree : 401 (l'écran de connexion expirée est déjà affiché, l'interrogation s'arrête).
type IssueActualisation = "ok" | "ignoree" | "echec" | "expiree";

const delaiReessai = (echecs: number) => DELAIS_REESSAI_MS[Math.min(Math.max(echecs, 1), DELAIS_REESSAI_MS.length) - 1];

export type ResultatRelance = { ok: true } | { ok: false; code: string };

export type EtatListe = "chargement" | "ok" | "erreur";

const SENS_PAR_DEFAUT: Record<TriDocuments, SensTri> = {
  importe_le: "desc",
  nom: "asc",
  matiere: "asc",
  statut: "asc",
};

// Liste des Documents : tri, recherche (anti-rebond), pagination par curseur opaque (rendu tel quel).
// Chaque chargement porte un numéro et une annulation : la réponse d'une requête périmée est ignorée.
interface Resultat {
  cle: string;
  etat: "ok" | "erreur";
  items: DocumentListe[];
  curseur: string | null;
  code: string;
}

interface Suite {
  cle: string;
  enCours: boolean;
  echec: boolean;
}

interface OptionsListe {
  /** Appelé une fois par Document qui passe à `termine` pendant que la page est ouverte. */
  surTermine?: (document: DocumentListe) => void;
}

export function useListeDocuments({ surTermine }: OptionsListe = {}) {
  const [tri, setTri] = useState<TriDocuments>("importe_le");
  const [sens, setSens] = useState<SensTri>("desc");
  const [q, setQ] = useState("");
  const [qApplique, setQApplique] = useState("");
  const [essai, setEssai] = useState(0);
  const [resultat, setResultat] = useState<Resultat | null>(null);
  const [suite, setSuite] = useState<Suite | null>(null);
  const [echecActu, setEchecActu] = useState<string | null>(null);
  const numero = useRef(0);
  const controleur = useRef<AbortController | null>(null);
  const onglet = useSyncExternalStore(abonnerVisibilite, ongletVisible, () => true);
  // Actualisation : une seule requête à la fois, réponses périmées ignorées.
  const enVol = useRef<Promise<IssueActualisation> | null>(null);
  const controleurActu = useRef<AbortController | null>(null);
  const version = useRef(0); // incrémentée par toute écriture locale des lignes (relance, ajout, page suivante)
  const itemsRef = useRef<DocumentListe[]>([]);
  const supprimes = useRef(new Set<string>()); // Documents supprimés : jamais réaffichés par une réponse tardive
  const curseurRef = useRef<string | null>(null);
  const echecsRef = useRef(0); // échecs d'actualisation consécutifs
  const [reessaiCle, setReessaiCle] = useState<string | null>(null);
  const cleRef = useRef("");
  const paramsRef = useRef({ tri, sens, q: qApplique });
  const surTermineRef = useRef(surTermine);
  const etaitCache = useRef(false);

  // Clé de la requête courante : un résultat d'une autre clé (tri, recherche ou essai précédent)
  // n'est jamais affiché. Le changement de clé réinitialise donc la pagination et le chargement.
  const cle = `${tri}|${sens}|${qApplique}|${essai}`;
  const courant = resultat?.cle === cle ? resultat : null;
  // Tri ou recherche : l'ancienne liste reste affichée (aria-busy) pendant le rechargement ;
  // les squelettes ne servent qu'au tout premier chargement (ou après une erreur).
  const rechargement = courant === null && resultat?.etat === "ok";
  const etat: EtatListe = courant?.etat ?? (rechargement ? "ok" : "chargement");
  const items = courant?.items ?? (rechargement && resultat ? resultat.items : []);
  const curseur = courant?.curseur ?? null;
  const codeErreur = courant?.code ?? "ERREUR_INCONNUE";
  const chargementPlus = suite?.cle === cle && suite.enCours;
  const echecPlus = suite?.cle === cle && suite.echec;
  const actif = courant?.etat === "ok" && courant.items.some(estActif);
  const actualisationEchouee = echecActu === cle;
  const reessai = reessaiCle === cle;

  useEffect(() => {
    itemsRef.current = courant?.items ?? [];
    curseurRef.current = courant?.curseur ?? null;
    cleRef.current = cle;
    paramsRef.current = { tri, sens, q: qApplique };
    surTermineRef.current = surTermine;
  });

  // Anti-rebond de la recherche : la saisie est conservée, la requête part après une courte pause.
  useEffect(() => {
    if (q === qApplique) return;
    const minuteur = setTimeout(() => setQApplique(q), DELAI_RECHERCHE_MS);
    return () => clearTimeout(minuteur);
  }, [q, qApplique]);

  // Chargement de la première page ; une requête périmée est annulée et sa réponse ignorée.
  useEffect(() => {
    const mien = ++numero.current;
    controleur.current?.abort();
    const c = new AbortController();
    controleur.current = c;
    listerDocuments({ tri, sens, q: qApplique, signal: c.signal }).then(
      (page) => {
        if (mien !== numero.current) return;
        const items = page.items.filter((d) => !supprimes.current.has(d.id));
        setResultat({ cle, etat: "ok", items, curseur: page.next_cursor, code: "" });
      },
      (e: unknown) => {
        if (mien !== numero.current || c.signal.aborted) return;
        setResultat({
          cle,
          etat: "erreur",
          items: [],
          curseur: null,
          code: e instanceof ErreurApi ? e.code : "ERREUR_INCONNUE",
        });
      },
    );
    return () => c.abort();
  }, [cle, tri, sens, qApplique]);

  const chargerPlus = useCallback(() => {
    if (!curseur || chargementPlus || etat !== "ok") return;
    const mien = numero.current;
    const c = controleur.current ?? new AbortController();
    version.current++;
    const versionLancement = version.current;
    setSuite({ cle, enCours: true, echec: false });
    listerDocuments({ tri, sens, q: qApplique, cursor: curseur, signal: c.signal }).then(
      (page) => {
        if (mien !== numero.current) return;
        if (version.current !== versionLancement) {
          // Une ligne a été écrite ou retirée entre-temps : réponse périmée, « Afficher plus » la redemandera.
          setSuite({ cle, enCours: false, echec: false });
          return;
        }
        version.current++;
        setResultat((r) => {
          if (!r || r.cle !== cle) return r;
          const connus = new Set(r.items.map((d) => d.id));
          return {
            ...r,
            items: [...r.items, ...page.items.filter((d) => !connus.has(d.id) && !supprimes.current.has(d.id))],
            curseur: page.next_cursor,
          };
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
    (colonne: TriDocuments) => {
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

  /**
   * Un Document tout juste importé apparaît en tête seulement si la vue le permet (recherche vide,
   * tri par date d'import décroissant, liste chargée) ; sinon la première page est rechargée.
   */
  const ajouterEnTete = useCallback(
    (document: DocumentListe) => {
      version.current++;
      if (q === "" && qApplique === "" && tri === "importe_le" && sens === "desc" && courant?.etat === "ok") {
        setResultat((r) => {
          if (!r || r.cle !== cle) return r;
          return { ...r, items: [document, ...r.items.filter((d) => d.id !== document.id)] };
        });
      } else {
        setEssai((n) => n + 1);
      }
    },
    [q, qApplique, tri, sens, cle, courant?.etat],
  );

  /**
   * Retire une ligne supprimée (story 2.8) sans rechargement. Si la page affichée se vide alors que d'autres
   * pages existent, la première page est rechargée.
   */
  const retirerLigne = useCallback(
    (id: string) => {
      version.current++;
      supprimes.current.add(id);
      const restants = itemsRef.current.filter((d) => d.id !== id);
      itemsRef.current = restants;
      setResultat((r) => (r && r.cle === cle ? { ...r, items: r.items.filter((d) => d.id !== id) } : r));
      if (restants.length === 0 && curseurRef.current) setEssai((n) => n + 1);
    },
    [cle],
  );

  /**
   * Actualise les lignes déjà chargées (même tri, même recherche) sans rien réinitialiser : les pages
   * sont reparcourues jusqu'à couvrir le nombre de lignes affichées (25 pages au plus) et fusionnées
   * avec la liste existante, jamais tronquée. Une seule requête à la fois, chacune bornée à 10 s ;
   * la réponse est ignorée si la vue a changé ou si une ligne a été écrite localement entre-temps.
   */
  const actualiser = useCallback((): Promise<IssueActualisation> => {
    if (enVol.current) return enVol.current;
    const cleLancement = cleRef.current;
    const versionLancement = version.current;
    const { tri: t, sens: s, q } = paramsRef.current;
    const voulues = Math.max(itemsRef.current.length, 1);
    const c = new AbortController();
    controleurActu.current = c;

    // Une page, avec son propre délai ; l'abandon de l'actualisation l'interrompt aussi.
    const unePage = async (cursor: string | null) => {
      const ci = new AbortController();
      let depasse = false;
      const surAbandon = () => ci.abort();
      c.signal.addEventListener("abort", surAbandon, { once: true });
      const minuteur = setTimeout(() => {
        depasse = true;
        ci.abort();
      }, DELAI_ACTUALISATION_MS);
      try {
        return await listerDocuments({ tri: t, sens: s, q, cursor, signal: ci.signal, sansRejeu: true });
      } catch (e) {
        if (depasse && !c.signal.aborted) throw new ErreurApi("SERVICE_INDISPONIBLE", 0);
        throw e;
      } finally {
        clearTimeout(minuteur);
        c.signal.removeEventListener("abort", surAbandon);
      }
    };

    const moi: { promesse?: Promise<IssueActualisation> } = {};
    const promesse: Promise<IssueActualisation> = (async (): Promise<IssueActualisation> => {
      try {
        const recus: DocumentListe[] = [];
        let cursor: string | null = null;
        for (let n = 0; n < PAGES_MAX_ACTUALISATION; n++) {
          const page = await unePage(cursor);
          recus.push(...page.items);
          cursor = page.next_cursor;
          if (!cursor || recus.length >= voulues) break;
        }
        if (c.signal.aborted || cleRef.current !== cleLancement || version.current !== versionLancement) {
          return "ignoree";
        }
        const vus = new Set<string>();
        const frais = recus.filter((d) => !supprimes.current.has(d.id) && !vus.has(d.id) && vus.add(d.id));
        const existants = itemsRef.current;
        // Fin de liste atteinte : la réponse fait foi (les lignes absentes ont disparu). Sinon les
        // lignes au-delà de la zone parcourue sont conservées, avec le curseur déjà connu.
        const apres = cursor ? existants.slice(frais.length).filter((d) => !vus.has(d.id)) : [];
        const fusion = [...frais, ...apres];
        const curseurFinal = cursor && apres.length > 0 ? curseurRef.current : cursor;
        const avant = new Map(existants.map((d) => [d.id, d.statut]));
        const termines = frais.filter((d) => {
          const ancien = avant.get(d.id);
          return d.statut === "termine" && (ancien === "en_attente" || ancien === "en_cours");
        });
        itemsRef.current = fusion;
        curseurRef.current = curseurFinal;
        setResultat((r) => (r && r.cle === cleLancement ? { ...r, items: fusion, curseur: curseurFinal } : r));
        termines.forEach((d) => surTermineRef.current?.(d));
        return "ok";
      } catch (e) {
        if (c.signal.aborted) return "ignoree";
        return e instanceof ErreurApi && e.status === 401 ? "expiree" : "echec";
      } finally {
        if (enVol.current === moi.promesse) enVol.current = null;
      }
    })();
    moi.promesse = promesse;
    enVol.current = promesse;
    return promesse;
  }, []);

  // Changement de vue (tri, recherche, rechargement) et démontage : l'actualisation en vol est abandonnée.
  useEffect(() => {
    return () => {
      controleurActu.current?.abort();
      enVol.current = null;
      echecsRef.current = 0;
    };
  }, [cle]);

  // Interrogation toutes les 2 s tant qu'un Document est actif (ou qu'une actualisation demandée à la
  // main a échoué), onglet visible. Après un échec : 3 s, 6 s puis 15 s. Une réponse ignorée ne change
  // ni le bandeau ni la cadence. Un 401 arrête l'interrogation. Au retour dans l'onglet, la première
  // actualisation est immédiate.
  useEffect(() => {
    if (!actif && !reessai) return;
    if (!onglet) {
      etaitCache.current = true;
      return;
    }
    let arrete = false;
    let minuteur: ReturnType<typeof setTimeout> | undefined;
    const planifier = (delai: number) => {
      minuteur = setTimeout(() => void tour(), delai);
    };
    const tour = async () => {
      const issue = await actualiser();
      if (arrete || issue === "expiree") return;
      if (issue === "ok") {
        echecsRef.current = 0;
        setEchecActu(null);
        setReessaiCle(null);
        planifier(INTERVALLE_ACTUALISATION_MS);
      } else if (issue === "ignoree") {
        planifier(INTERVALLE_ACTUALISATION_MS);
      } else {
        echecsRef.current++;
        setEchecActu(cleRef.current);
        planifier(delaiReessai(echecsRef.current));
      }
    };
    const delaiInitial = etaitCache.current
      ? 0
      : echecsRef.current > 0
        ? delaiReessai(echecsRef.current)
        : INTERVALLE_ACTUALISATION_MS;
    etaitCache.current = false;
    planifier(delaiInitial);
    return () => {
      arrete = true;
      clearTimeout(minuteur);
    };
  }, [actif, reessai, onglet, cle, actualiser]);

  /**
   * Actualisation demandée après un refus de relance : attend la requête éventuellement en vol (son
   * instantané est antérieur), en lance une fraîche, et en cas d'échec affiche le bandeau et confie
   * les nouvelles tentatives à l'interrogation, même si plus aucun Document n'est actif.
   */
  const actualiserFrais = useCallback(async () => {
    const cleDebut = cleRef.current;
    if (enVol.current) await enVol.current;
    const issue = await actualiser();
    if (cleRef.current !== cleDebut) return;
    if (issue === "echec") {
      echecsRef.current++;
      setEchecActu(cleDebut);
      setReessaiCle(cleDebut);
    } else if (issue === "ignoree") {
      setReessaiCle(cleDebut);
    } else if (issue === "ok") {
      echecsRef.current = 0;
      setEchecActu(null);
      setReessaiCle(null);
    }
  }, [actualiser]);

  /** Le Document renvoyé par le serveur remplace la ligne (sans rechargement). */
  const remplacerLigne = useCallback(
    (document: DocumentListe) => {
      version.current++;
      itemsRef.current = itemsRef.current.map((d) => (d.id === document.id ? document : d));
      setResultat((r) =>
        r && r.cle === cle ? { ...r, items: r.items.map((d) => (d.id === document.id ? document : d)) } : r,
      );
    },
    [cle],
  );

  /** Relance l'indexation ; `409` et `404` actualisent la liste (la ligne change ou disparaît). */
  const relancer = useCallback(
    async (id: string): Promise<ResultatRelance> => {
      try {
        const document = await relancerIndexation(id);
        remplacerLigne(document);
        return { ok: true };
      } catch (e) {
        const code = e instanceof ErreurApi ? e.code : "ERREUR_INCONNUE";
        if (code === "INDEXATION_NON_RELANCABLE" || code === "DOCUMENT_INTROUVABLE") await actualiserFrais();
        return { ok: false, code };
      }
    },
    [remplacerLigne, actualiserFrais],
  );

  return {
    actualisationEchouee,
    relancer,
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
    ajouterEnTete,
    retirerLigne,
  };
}
