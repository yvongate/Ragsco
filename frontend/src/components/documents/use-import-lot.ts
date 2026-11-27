"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ErreurApi } from "@/lib/api/client";
import { ErreurImport, envoyerDocument, estExpiration, type DocumentListe } from "@/lib/documents/api";
import { TEXTES_IMPORT_LOT } from "@/lib/messages";
import {
  ajouterAuLot,
  erreurLocale,
  estComplete,
  estEnvoyable,
  matiereFinale,
  propager,
  type DepotExtrait,
  type ErreurLigne,
  type LigneLot,
} from "@/lib/documents/lot";

export interface BilanLot {
  importes: number;
  echecs: number;
}

/** Avis affiché au-dessus des lignes ; la clé change à chaque dépôt pour que le même avis soit réannoncé. */
export interface AvisLot {
  cle: number;
  texte: string;
}
let compteurAvis = 0;
const versAvis = (textes: string[]): AvisLot[] => textes.map((texte) => ({ cle: ++compteurAvis, texte }));

export interface LigneAffichee {
  ligne: LigneLot;
  erreurLocale: ErreurLigne | null;
  complete: boolean;
}

export type ModificationLigne = Partial<
  Pick<LigneLot, "nom" | "nomModifie" | "matiere" | "nouvelleMatiere" | "categorie" | "description">
> & { toucher?: string };

interface Options {
  onImporte: (document: DocumentListe) => void;
  /** Fin d'un lot (jamais pendant une suspension) : sert à l'annonce unique et au toast. */
  onFinLot?: (bilan: BilanLot) => void;
  /** Plus aucune ligne après un lot : le formulaire peut se refermer. */
  onVide?: () => void;
  depotInitial?: DepotExtrait;
}

// Import par lot : lignes de préparation, envois séquentiels (un seul à la fois), erreur et relance par
// ligne, suspension sur `CONNEXION_EXPIREE`. L'état des lignes est aussi tenu dans une référence pour
// que la boucle d'envoi lise toujours la version courante.
export function useImportLot({ onImporte, onFinLot, onVide, depotInitial }: Options) {
  const [initial] = useState(() => ajouterAuLot([], depotInitial ?? { fichiers: [], dossiers: 0 }, false));
  const [lignes, setLignes] = useState<LigneLot[]>(initial.lignes);
  const lignesRef = useRef<LigneLot[]>(initial.lignes);
  const [avis, setAvis] = useState<AvisLot[]>(() => versAvis(initial.avis));
  const [appliquerATous, setAppliquer] = useState(false);
  const appliquerRef = useRef(false);
  const [enCours, setEnCours] = useState(false);
  const enCoursRef = useRef(false);
  const [suspendu, setSuspendu] = useState(false);
  const controleur = useRef<AbortController | null>(null);
  const bilan = useRef<BilanLot>({ importes: 0, echecs: 0 });
  const rappels = useRef({ onImporte, onFinLot, onVide });
  useEffect(() => {
    rappels.current = { onImporte, onFinLot, onVide };
  });

  const maj = useCallback((fn: (l: LigneLot[]) => LigneLot[]) => {
    lignesRef.current = fn(lignesRef.current);
    setLignes(lignesRef.current);
  }, []);
  const majLigne = useCallback(
    (cle: string, patch: Partial<LigneLot>) => maj((ls) => ls.map((l) => (l.cle === cle ? { ...l, ...patch } : l))),
    [maj],
  );

  // Abandon (« Annuler » ou sortie de page) : l'envoi en cours est interrompu et le bilan des documents
  // déjà importés est annoncé une fois ; les lignes importées quittent la préparation.
  const abandonner = useCallback(() => {
    if (!enCoursRef.current) return;
    enCoursRef.current = false;
    controleur.current?.abort();
    const fin = bilan.current;
    bilan.current = { importes: 0, echecs: 0 };
    maj((ls) => ls.filter((l) => l.etat !== "importe").map((l) => (l.etat === "file" || l.etat === "envoi" ? { ...l, etat: "prete", progression: 0 } : l)));
    setEnCours(false);
    if (fin.importes + fin.echecs > 0) rappels.current.onFinLot?.(fin);
  }, [maj]);
  const abandonnerRef = useRef(abandonner);
  useEffect(() => {
    abandonnerRef.current = abandonner;
  });
  useEffect(() => () => abandonnerRef.current(), []);

  // Avertissement du navigateur tant qu'un envoi est en cours (fermeture d'onglet, changement d'adresse).
  useEffect(() => {
    if (!enCours) return;
    const surDepart = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", surDepart);
    return () => window.removeEventListener("beforeunload", surDepart);
  }, [enCours]);

  const ajouter = useCallback(
    (depot: DepotExtrait) => {
      if (enCoursRef.current) {
        setAvis(versAvis([TEXTES_IMPORT_LOT.attendreFin]));
        return;
      }
      const suite = ajouterAuLot(lignesRef.current, depot, appliquerRef.current);
      setAvis(versAvis(suite.avis));
      maj(() => suite.lignes);
    },
    [maj],
  );

  const retirer = useCallback(
    (cle: string) => {
      const ligne = lignesRef.current.find((l) => l.cle === cle);
      if (!ligne || ligne.etat === "file" || ligne.etat === "envoi") return;
      setAvis([]);
      maj((ls) => ls.filter((l) => l.cle !== cle));
    },
    [maj],
  );

  const modifier = useCallback(
    (cle: string, { toucher, ...patch }: ModificationLigne) => {
      maj((ls) => {
        const suite = ls.map((l) =>
          l.cle === cle
            ? {
                ...l,
                ...patch,
                touches: toucher ? { ...l.touches, [toucher]: true } : l.touches,
                modifie: {
                  matiere: l.modifie.matiere || patch.matiere !== undefined || patch.nouvelleMatiere !== undefined,
                  categorie: l.modifie.categorie || patch.categorie !== undefined,
                },
              }
            : l,
        );
        return appliquerRef.current && suite[0]?.cle === cle ? propager(suite) : suite;
      });
    },
    [maj],
  );

  const changerAppliquer = useCallback(
    (valeur: boolean) => {
      appliquerRef.current = valeur;
      setAppliquer(valeur);
      if (valeur) maj(propager);
    },
    [maj],
  );

  const lancerCles = useCallback(
    async (cles: string[]) => {
      if (enCoursRef.current || cles.length === 0) return;
      enCoursRef.current = true;
      setEnCours(true);
      setSuspendu(false);
      setAvis([]);
      const c = new AbortController();
      controleur.current = c;
      maj((ls) => ls.map((l) => (cles.includes(l.cle) ? { ...l, etat: "file", progression: 0, erreur: null } : l)));
      let interrompu = false;
      for (const cle of cles) {
        const ligne = lignesRef.current.find((l) => l.cle === cle);
        if (!ligne || ligne.etat !== "file") continue; // jamais de renvoi d'un fichier déjà importé
        majLigne(cle, { etat: "envoi", progression: 0 });
        try {
          const document = await envoyerDocument(
            {
              fichier: ligne.fichier,
              nom: ligne.nom.trim(),
              matiere: matiereFinale(ligne),
              categorie: ligne.categorie,
              description: ligne.description,
            },
            { signal: c.signal, sansRedirection: true, surProgression: (p) => majLigne(cle, { progression: p }) },
          );
          majLigne(cle, { etat: "importe", progression: 100, erreur: null });
          bilan.current.importes++;
          rappels.current.onImporte(document);
        } catch (e) {
          if (c.signal.aborted) {
            enCoursRef.current = false;
            return;
          }
          if (estExpiration(e)) {
            // Session expirée : le lot est suspendu, les lignes restantes et leur saisie sont conservées.
            maj((ls) => ls.map((l) => (l.etat === "file" || l.etat === "envoi" ? { ...l, etat: "prete", progression: 0 } : l)));
            interrompu = true;
            break;
          }
          majLigne(cle, {
            etat: "erreur",
            progression: 0,
            erreur: {
              code: e instanceof ErreurApi ? e.code : "ERREUR_INCONNUE",
              documentId: e instanceof ErreurImport ? e.documentId : undefined,
              formatDetecte: e instanceof ErreurImport ? e.formatDetecte : undefined,
            },
          });
          bilan.current.echecs++;
        }
      }
      enCoursRef.current = false;
      setEnCours(false);
      if (interrompu) {
        setSuspendu(true);
        return;
      }
      // Fin du lot : les lignes réussies quittent la préparation, les lignes en erreur restent.
      maj((ls) => ls.filter((l) => l.etat !== "importe"));
      const fin = bilan.current;
      bilan.current = { importes: 0, echecs: 0 };
      rappels.current.onFinLot?.(fin);
      if (lignesRef.current.length === 0) rappels.current.onVide?.();
    },
    [maj, majLigne],
  );

  const affichees: LigneAffichee[] = useMemo(
    () => lignes.map((ligne) => ({ ligne, erreurLocale: erreurLocale(ligne, lignes), complete: estComplete(ligne) })),
    [lignes],
  );
  const nbEnvoyables = useMemo(() => lignes.filter((l) => estEnvoyable(l, lignes)).length, [lignes]);

  const lancer = useCallback(
    () => lancerCles(lignesRef.current.filter((l) => estEnvoyable(l, lignesRef.current)).map((l) => l.cle)),
    [lancerCles],
  );
  // « Réessayer » ciblé : seule la ligne concernée repart, et seulement si elle est relançable.
  const reessayer = useCallback(
    (cle: string) => {
      const ligne = lignesRef.current.find((l) => l.cle === cle);
      if (ligne && ligne.etat === "erreur" && estEnvoyable(ligne, lignesRef.current)) void lancerCles([cle]);
    },
    [lancerCles],
  );
  return {
    lignes: affichees,
    avis,
    appliquerATous,
    changerAppliquer,
    enCours,
    suspendu,
    nbEnvoyables,
    ajouter,
    retirer,
    modifier,
    lancer: () => void lancer(),
    reessayer,
    abandonner,
  };
}
