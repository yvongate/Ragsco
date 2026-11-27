"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ErreurApi } from "@/lib/api/client";
import { estUuid } from "@/lib/documents/format";
import { listerMessages, type MessageSession } from "@/lib/sessions/api";

export type EtatConversation = "chargement" | "ok" | "introuvable" | "erreur" | "expire";

export type StatutPrecedents = "repos" | "chargement" | "erreur";

type Resultat =
  | {
      pour: string;
      essai: number;
      etat: "ok";
      messages: MessageSession[];
      /** Curseur de la page des messages plus anciens ; nul quand tout l'historique est chargé (story 4.2). */
      curseur: string | null;
      precedents: StatutPrecedents;
      codePrecedents: string;
    }
  | { pour: string; essai: number; etat: "introuvable" }
  | { pour: string; essai: number; etat: "expire" }
  | { pour: string; essai: number; etat: "erreur"; code: string };

const AUCUN: MessageSession[] = [];

/**
 * Fusionne la dernière page relue dans les messages déjà chargés, sans doublon : les messages plus anciens que la page
 * relue sont conservés (avec leur curseur) ; la page relue remplace tout le reste (une Réponse masquée ou reclassée
 * disparaît, une nouvelle apparaît). Si la page relue couvre tout ce qui était chargé, son curseur est adopté.
 */
export function fusionnerDernierePage(
  charges: readonly MessageSession[],
  curseurCharge: string | null,
  page: readonly MessageSession[],
  curseurPage: string | null,
): { messages: MessageSession[]; curseur: string | null } {
  if (page.length === 0) return { messages: [], curseur: curseurPage };
  const ids = new Set(page.map((m) => m.id));
  const debut = Date.parse(page[0].cree_le);
  const prefixe = charges.filter((m) => !ids.has(m.id) && Date.parse(m.cree_le) < debut);
  return prefixe.length > 0
    ? { messages: [...prefixe, ...page], curseur: curseurCharge }
    : { messages: [...page], curseur: curseurPage };
}

// Chargement de la conversation d'une Session. Le résultat est rattaché à l'identifiant de Session ET à
// l'essai : un résultat qui ne correspond pas à la Session affichée n'est jamais utilisé (aucune fuite
// d'une Session à l'autre) et une réponse tardive est ignorée (requête annulée à chaque changement).
// `sansChargement` : Session qui vient d'être créée par l'envoi d'une première question (story 3.5) ; sa
// conversation est vide par construction et la question locale est affichée par la vue : aucun appel.
export function useConversation(sessionId: string, sansChargement = false) {
  const valide = estUuid(sessionId);
  const [essai, setEssai] = useState(0);
  const [resultat, setResultat] = useState<Resultat | null>(null);
  const essaiCourant = useRef(essai);
  useEffect(() => {
    essaiCourant.current = essai;
  });

  useEffect(() => {
    if (!valide || sansChargement) return;
    const c = new AbortController();
    listerMessages(sessionId, { signal: c.signal }).then(
      (r) => {
        if (!c.signal.aborted) {
          setResultat({
            pour: sessionId,
            essai,
            etat: "ok",
            messages: r.items,
            curseur: r.next_cursor ?? null,
            precedents: "repos",
            codePrecedents: "",
          });
        }
      },
      (e: unknown) => {
        if (c.signal.aborted) return;
        if (e instanceof ErreurApi && e.code === "SESSION_INTROUVABLE") {
          setResultat({ pour: sessionId, essai, etat: "introuvable" });
        } else if (e instanceof ErreurApi && e.status === 401 && e.code === "CONNEXION_EXPIREE") {
          // Redirection vers la connexion déjà lancée par le client d'API : aucun écran d'erreur entre-temps.
          setResultat({ pour: sessionId, essai, etat: "expire" });
        } else {
          const code = e instanceof ErreurApi ? e.code : "ERREUR_INCONNUE";
          setResultat({ pour: sessionId, essai, etat: "erreur", code });
        }
      },
    );
    return () => c.abort();
  }, [sessionId, valide, essai, sansChargement]);

  const reessayer = useCallback(() => {
    setResultat(null);
    setEssai((n) => n + 1);
  }, []);

  // Relecture silencieuse de la DERNIÈRE page (sans écran de chargement) après une régénération échouée (story 3.12) ou
  // pour « Actualiser » (story 4.2) : `relire` renvoie les messages de la dernière page (nul si la relecture échoue :
  // l'affichage actuel est conservé) ; l'appelant décide ensuite de les adopter (`adopter`) en même temps qu'il oublie les
  // envois locaux, jamais l'un sans l'autre. L'adoption fusionne sans doublon avec les pages plus anciennes déjà chargées.
  const curseurRelu = useRef<string | null>(null);
  const relire = useCallback(async (): Promise<MessageSession[] | null> => {
    if (!valide) return null;
    try {
      const page = await listerMessages(sessionId);
      curseurRelu.current = page.next_cursor ?? null;
      return page.items;
    } catch {
      return null;
    }
  }, [sessionId, valide]);
  const adopter = useCallback(
    (messages: MessageSession[]) => {
      const lu = curseurRelu.current;
      setResultat((p) => {
        const charge = p && p.pour === sessionId && p.etat === "ok" ? p : null;
        const f = fusionnerDernierePage(charge?.messages ?? AUCUN, charge?.curseur ?? null, messages, lu);
        return {
          pour: sessionId,
          essai: essaiCourant.current,
          etat: "ok",
          messages: f.messages,
          curseur: f.curseur,
          precedents: charge?.precedents ?? "repos",
          codePrecedents: charge?.codePrecedents ?? "",
        };
      });
    },
    [sessionId],
  );

  // Page plus ancienne (story 4.2) : par curseur ; les messages déjà chargés sont conservés quoi qu'il arrive, un échec
  // laisse « Réessayer » (même curseur). Jamais deux chargements en parallèle.
  const curseurAffiche = resultat && resultat.pour === sessionId && resultat.etat === "ok" ? resultat.curseur : null;
  const precedentsEnCours = useRef(false);
  const arret = useRef<AbortController | null>(null);
  useEffect(() => {
    // Le contrôleur peut déjà avoir été créé par `chargerPrecedents` (clic avant l'exécution de cet effet).
    const ac = arret.current ?? new AbortController();
    arret.current = ac;
    return () => {
      ac.abort();
      arret.current = null;
    };
  }, [sessionId]);
  const majOk = useCallback(
    (f: (p: Extract<Resultat, { etat: "ok" }>) => Resultat) =>
      setResultat((p) => (p && p.pour === sessionId && p.etat === "ok" ? f(p) : p)),
    [sessionId],
  );
  // Le curseur vient du rendu affiché (jamais d'une ref mise à jour par un effet : un clic qui précède cet effet serait perdu).
  const chargerPrecedents = useCallback(async () => {
    const avant = curseurAffiche;
    if (!valide || avant === null || precedentsEnCours.current) return;
    const ac = (arret.current ??= new AbortController());
    precedentsEnCours.current = true;
    majOk((p) => ({ ...p, precedents: "chargement", codePrecedents: "" }));
    try {
      const page = await listerMessages(sessionId, { avant, signal: ac.signal });
      if (ac.signal.aborted) return;
      majOk((p) => {
        const connus = new Set(p.messages.map((m) => m.id));
        return {
          ...p,
          messages: [...page.items.filter((m) => !connus.has(m.id)), ...p.messages],
          curseur: page.next_cursor ?? null,
          precedents: "repos",
          codePrecedents: "",
        };
      });
    } catch (e) {
      if (ac.signal.aborted) return;
      if (e instanceof ErreurApi && e.code === "SESSION_INTROUVABLE") {
        setResultat({ pour: sessionId, essai: essaiCourant.current, etat: "introuvable" });
      } else if (e instanceof ErreurApi && e.status === 401 && e.code === "CONNEXION_EXPIREE") {
        majOk((p) => ({ ...p, precedents: "repos" })); // redirection vers la connexion déjà lancée
      } else {
        const code = e instanceof ErreurApi ? e.code : "ERREUR_INCONNUE";
        majOk((p) => ({ ...p, precedents: "erreur", codePrecedents: code }));
      }
    } finally {
      precedentsEnCours.current = false;
    }
  }, [sessionId, valide, majOk, curseurAffiche]);

  const base = { reessayer, relire, adopter, chargerPrecedents };
  const sans = { curseur: null, precedents: "repos" as StatutPrecedents, codePrecedents: "" };
  // Identifiant mal formé : même écran qu'une Session inconnue, sans appel (le serveur répondrait 404).
  if (!valide) return { etat: "introuvable" as EtatConversation, messages: AUCUN, codeErreur: "", ...sans, ...base };
  const courant = resultat && resultat.pour === sessionId && resultat.essai === essai ? resultat : null;
  // Session neuve : conversation vide par construction, sauf relecture explicite (`adopter`).
  if (sansChargement && !courant) return { etat: "ok" as EtatConversation, messages: AUCUN, codeErreur: "", ...sans, ...base };
  if (!courant) return { etat: "chargement" as EtatConversation, messages: AUCUN, codeErreur: "", ...sans, ...base };
  const ok = courant.etat === "ok" ? courant : null;
  return {
    etat: courant.etat as EtatConversation,
    messages: ok ? ok.messages : AUCUN,
    codeErreur: courant.etat === "erreur" ? courant.code : "",
    curseur: ok ? ok.curseur : null,
    precedents: ok ? ok.precedents : ("repos" as StatutPrecedents),
    codePrecedents: ok ? ok.codePrecedents : "",
    ...base,
  };
}
