// Envoi en cours d'une question et lecture de la Réponse en direct (story 3.5a).
//
// Petit store de module (hors React) partagé entre l'Accueil et `/session/[id]` : la navigation de
// l'Accueil vers la page de Session démonte l'Accueil, le flux, lui, continue ici et la page de Session
// l'adopte. Le flux n'est annulé que par le démontage de la page de Session (`detacherSession`), jamais par
// celui de l'Accueil. Un seul flux à la fois.

import { DELAI_REVEIL_MS, DUREE_MAX_MS, ErreurApi, INTERVALLE_REJEU_MS } from "@/lib/api/client";
import { lireEvenements } from "@/lib/sse/lecteur";
import type { EvenementFlux, SourceCiteeFlux } from "@/lib/sse/evenements";
import { dormir } from "./attente";
import { creerSession, envoyerQuestion, regenererReponse } from "./api";
import { actualiserListe } from "./liste";
import { estRefus } from "./refus";

export type FinFlux = Extract<EvenementFlux, { nom: "fin" }>;
/** Événement `etape` reçu avant la fin (conservé dans l'ordre de réception). */
export type EtapeRecue = Extract<EvenementFlux, { nom: "etape" }>;

/** La Réponse de cet envoi a-t-elle été refusée une première fois puis reprise (étape `reprise`) ? */
export function estReprise(e: Pick<EnvoiLocal, "etapes">): boolean {
  return e.etapes.some((x) => x.etape === "reprise");
}

/**
 * Reprise abandonnée (Stop, flux coupé) : le serveur écrit la Réponse `retiree`, vide. Le texte partiel, non contrôlé, est
 * effacé et le retrait affiché (le motif déjà reçu est conservé) ; une régénération reste à la place de la Réponse visée.
 */
function retraitDeReprise(e: EnvoiLocal): EnvoiLocal {
  return { ...e, phase: "termine", retiree: true, motifRetrait: e.motifRetrait ?? "sources_insuffisantes", texte: "", sources: null };
}

/** Question et Réponse en cours (ou terminée) affichées avant tout rechargement depuis l'API. */
export interface EnvoiLocal {
  clientMessageId: string;
  question: string;
  phase: "en_cours" | "termine";
  /** Texte reçu jusqu'ici (jetons ajoutés). */
  texte: string;
  fin: FinFlux | null;
  /** Étapes de recherche reçues dans l'ordre (jamais rechargées depuis l'historique). */
  etapes: readonly EtapeRecue[];
  /** Sources reçues, cours puis web (événement `sources`, avant `fin`) ; nul tant qu'il n'est pas arrivé (story 3.9). */
  sources: readonly SourceCiteeFlux[] | null;
  /** Code d'une erreur signalée dans le flux (panne ou refus) ou coupure du flux ; nul sinon. */
  codePanne: string | null;
  /** Réponse retirée (`retrait` ou `fin.statut = "retiree"`) : le texte reçu n'est jamais affiché. */
  retiree: boolean;
  /** Motif du retrait (`retrait.motif`, story 5.8) : choisit la phrase du bandeau ; absent ou nul : phrase neutre. */
  motifRetrait?: string | null;
  /**
   * Régénération (story 3.12) : identifiant du message auquel ce flux répond (le dernier de la Session). Absent ou nul :
   * envoi d'une question. Une régénération n'a pas de question (`question` vide) et remplace visuellement la Réponse visée.
   */
  remplaceMessageId?: string | null;
  /** Arrêt volontaire (story 3.13) : le texte déjà reçu est conservé, mention « Génération interrompue. ». */
  interrompue?: boolean;
  /**
   * Question envoyée après l'avertissement de données personnelles (story 5.4) : « Renvoyer » renvoie le même drapeau
   * (`pii_confirmee`) avec le même identifiant et le même contenu, sans redemander la confirmation.
   */
  piiConfirmee?: boolean;
  /** Le flux de la Réponse a été ouvert (le serveur a accepté la question) : sert à choisir « Régénérer » ou « Renvoyer » après un arrêt. */
  ouvert?: boolean;
}

/** Échec AVANT le flux : rien n'est enregistré, la question est à remettre dans le compositeur. */
export interface EchecEnvoi {
  cle: number;
  sessionId: string;
  question: string;
  code: string;
}

export interface EtatEnvoi {
  /** Session des `envois` ; nul au repos. */
  sessionId: string | null;
  envois: readonly EnvoiLocal[];
  echec: EchecEnvoi | null;
  /** Session créée depuis l'Accueil sans question encore acceptée : réutilisée au renvoi. */
  sessionEnAttente: string | null;
  /** Session créée par l'envoi en cours : sa conversation est vide, aucun chargement n'est nécessaire. */
  sessionNeuve: string | null;
  /** Envoi sans réponse depuis plus de 8 s (story 3.13) : bandeau « Réveil du serveur… » au-dessus du compositeur. */
  reveil: boolean;
  /**
   * Limite par minute reçue (`429 RATE_LIMITED` à l'envoi, story 5.3) : fin du décompte (horloge locale). Propre au compte, pas à
   * une Session : conservée quand l'Étudiant change de page. Un second `429` remplace l'objet (`cle` change : le décompte repart).
   */
  limite: LimiteEnvoi | null;
  /**
   * Confirmation d'envoi en attente (story 5.4) : le serveur a répondu `422 PII_CONFIRMATION_REQUISE` (rien n'est enregistré). La bulle
   * est retirée, la question revient dans le compositeur et le dialogue demande confirmation. Pur état d'écran : jamais rechargé.
   */
  confirmationPii: ConfirmationPii | null;
}

export interface ConfirmationPii {
  cle: number;
  sessionId: string;
  /** Identifiant de l'envoi, conservé : « Envoyer quand même » renvoie la MÊME question avec le MÊME `client_message_id`. */
  clientMessageId: string;
  question: string;
}

export interface LimiteEnvoi {
  cle: number;
  /** Durée du décompte à l'origine (secondes, déjà bornée) : sert de plafond à l'affichage. */
  secondes: number;
  /** Instant de reprise (`Date.now()` + `retry_after`). Jamais affiché : seul le décompte restant l'est. */
  finA: number;
}

export type ResultatEnvoiLocal = { ok: true } | { ok: false; code: string };

const ETAT_INITIAL: EtatEnvoi = {
  sessionId: null,
  envois: [],
  echec: null,
  sessionEnAttente: null,
  sessionNeuve: null,
  reveil: false,
  limite: null,
  confirmationPii: null,
};

/** `retry_after` absent ou illisible : durée de repli ; plafond pour qu'une valeur aberrante ne bloque jamais l'envoi. */
export const LIMITE_REPLI_S = 10;
export const LIMITE_MAX_S = 300;

let compteurLimite = 0;
let compteurPii = 0;

let etat: EtatEnvoi = ETAT_INITIAL;
let controleur: AbortController | null = null;
let compteurEchec = 0;
// Pages de Session actuellement à l'écran (attachées) et délai laissé à la navigation depuis l'Accueil.
const attachees = new Set<string>();
const adoptions = new Map<string, ReturnType<typeof setTimeout>>();
// Confirmation de données personnelles reçue alors que l'Accueil se démonte (story 5.4) : purgée si la page de Session ne l'adopte pas.
const adoptionsPii = new Map<string, ReturnType<typeof setTimeout>>();
let delaiAdoptionMs = 5000;

/** Pour les tests : délai laissé à la page de Session pour adopter le flux après l'Accueil. */
export function definirDelaiAdoption(ms: number): void {
  delaiAdoptionMs = ms;
}
const abonnes = new Set<() => void>();
const detachements = new Map<string, ReturnType<typeof setTimeout>>();

function maj(partiel: Partial<EtatEnvoi>): void {
  etat = { ...etat, ...partiel };
  abonnes.forEach((rappel) => rappel());
}

export function lireEtatEnvoi(): EtatEnvoi {
  return etat;
}

export function abonnerEnvoi(rappel: () => void): () => void {
  abonnes.add(rappel);
  return () => {
    abonnes.delete(rappel);
  };
}

export function envoiEnCours(): boolean {
  return etat.envois.some((e) => e.phase === "en_cours");
}

/** Un `429 RATE_LIMITED` vient d'être reçu à l'envoi : le décompte démarre (ou repart avec la nouvelle valeur, sans second bandeau). */
function signalerLimite(retryAfter: number | undefined): void {
  const secondes = Number.isFinite(retryAfter) && (retryAfter as number) >= 1 ? Math.min(Math.trunc(retryAfter as number), LIMITE_MAX_S) : LIMITE_REPLI_S;
  maj({ limite: { cle: ++compteurLimite, secondes, finA: Date.now() + secondes * 1000 } });
}

function codeDe(e: unknown): string {
  return e instanceof ErreurApi ? e.code : "ERREUR_INCONNUE";
}

function nouvelUuid(): string {
  if (typeof globalThis.crypto?.randomUUID === "function") return globalThis.crypto.randomUUID();
  // Repli (contexte non sécurisé) : UUID v4 depuis getRandomValues.
  const o = globalThis.crypto.getRandomValues(new Uint8Array(16));
  o[6] = (o[6] & 0x0f) | 0x40;
  o[8] = (o[8] & 0x3f) | 0x80;
  const h = Array.from(o, (b) => b.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

function majEnvoi(id: string, change: (e: EnvoiLocal) => EnvoiLocal): void {
  maj({ envois: etat.envois.map((e) => (e.clientMessageId === id ? change(e) : e)) });
}

function echecAvantFlux(c: AbortController, sessionId: string, id: string, question: string, code: string): void {
  // Publié au tour d'horloge suivant : le compositeur a alors fini de traiter le succès de l'envoi (il vide
  // son champ une fois la promesse résolue) ; la question remise dans le champ n'est ni effacée ni dupliquée.
  setTimeout(() => {
    if (c.signal.aborted) return;
    // La bulle provisoire est retirée ; la question sera remise telle quelle dans le compositeur.
    maj({
      envois: etat.envois.filter((e) => e.clientMessageId !== id),
      echec: { cle: ++compteurEchec, sessionId, question, code },
    });
  }, 0);
}

/**
 * `422 PII_CONFIRMATION_REQUISE` (story 5.4) : rien n'est enregistré côté serveur. La bulle provisoire est retirée, la question revient
 * dans le compositeur (mécanisme de l'échec avant le flux, sans message d'erreur) et le dialogue de confirmation s'ouvre.
 */
function demanderConfirmationPii(c: AbortController, sessionId: string, id: string, question: string): void {
  setTimeout(() => {
    if (c.signal.aborted) return;
    maj({
      envois: etat.envois.filter((e) => e.clientMessageId !== id),
      echec: { cle: ++compteurEchec, sessionId, question, code: "PII_CONFIRMATION_REQUISE" },
      confirmationPii: { cle: ++compteurPii, sessionId, clientMessageId: id, question },
    });
  }, 0);
}

// Pannes d'ouverture (JSON AVANT le flux, rien d'enregistré) pour lesquelles la question reste dans sa bulle avec
// « Renvoyer » (même `client_message_id`, même contenu) au lieu d'être remise dans le compositeur.
const CODES_RENVOYABLES = new Set([
  "FOURNISSEUR_IA_INDISPONIBLE",
  "IA_CREDIT_EPUISE", // crédit épuisé : question gardée dans sa bulle, jamais rejouée, sans « Renvoyer » (`CODES_SANS_RENVOI`)
  "RECHERCHE_INDISPONIBLE",
  "SERVICE_INDISPONIBLE",
  "AUTH_INDISPONIBLE",
]);
// Codes rejoués automatiquement (serveur en veille) : l'envoi est idempotent grâce au même `client_message_id`.
const CODES_REJOUABLES = new Set(["SERVICE_INDISPONIBLE", "AUTH_INDISPONIBLE"]);

/**
 * Ouvre le flux d'une question (story 3.13) : sans réponse après 8 s, le bandeau « Réveil du serveur… » s'affiche ;
 * un échec d'indisponibilité (réseau, 502/503/504, `SERVICE_INDISPONIBLE`, `AUTH_INDISPONIBLE`) est rejoué toutes les 3 s avec
 * le MÊME `client_message_id` pendant 90 s au plus (seule requête POST rejouée automatiquement). Passé 90 s :
 * `SERVICE_INDISPONIBLE`. Le bandeau disparaît à la première réponse. Tout autre code est remonté tel quel.
 */
/** Essais d'ouverture d'un envoi (lu par `executer` pour distinguer un premier envoi d'un rejeu). */
interface SuiviEssais {
  essais: number;
}

async function ouvrirEnvoi(
  c: AbortController,
  sessionId: string,
  id: string,
  question: string,
  suivi: SuiviEssais,
  renvoi: boolean,
  piiConfirmee = false,
): Promise<ReadableStream<Uint8Array>> {
  // Signal du fetch : suit l'annulation de l'envoi (Stop, démontage) pour toute la vie du flux, plus l'échéance de 90 s.
  const limite = new AbortController();
  c.signal.addEventListener("abort", () => limite.abort(c.signal.reason), { once: true });
  let rejeterEcheance!: (e: unknown) => void;
  const echeance = new Promise<never>((_, ko) => {
    rejeterEcheance = ko;
  });
  echeance.catch(() => undefined);
  const minuteurEcheance = setTimeout(() => {
    limite.abort();
    rejeterEcheance(new ErreurApi("SERVICE_INDISPONIBLE", 0));
  }, DUREE_MAX_MS);
  const minuteurReveil = setTimeout(() => {
    if (!c.signal.aborted) maj({ reveil: true });
  }, DELAI_REVEIL_MS);
  try {
    for (;;) {
      suivi.essais += 1;
      // Rejeu ou renvoi : un `401` n'est jamais une redirection silencieuse, la question est affichée (« Se reconnecter »).
      const tentative = envoyerQuestion(sessionId, { client_message_id: id, contenu: question, ...(piiConfirmee ? { pii_confirmee: true } : {}) }, limite.signal, {
        sansEcran: renvoi || suivi.essais > 1,
      });
      // Un flux obtenu après l'échéance ou l'annulation est refermé, jamais laissé ouvert.
      tentative.then(
        (flux) => {
          if (limite.signal.aborted) void flux.cancel().catch(() => undefined);
        },
        () => undefined,
      );
      try {
        return await Promise.race([tentative, echeance]);
      } catch (e) {
        if (c.signal.aborted) throw e;
        // Échéance de 90 s atteinte (la tentative en cours a été annulée) : indisponibilité.
        if (limite.signal.aborted) throw new ErreurApi("SERVICE_INDISPONIBLE", 0);
        if (!CODES_REJOUABLES.has(codeDe(e))) throw e;
        // Une requête restée suspendue n'est pas dupliquée (une seule tentative en vol) ; la pause est annulable.
        try {
          await Promise.race([dormir(INTERVALLE_REJEU_MS, limite.signal), echeance]);
        } catch (e2) {
          if (c.signal.aborted) throw e2;
          throw new ErreurApi("SERVICE_INDISPONIBLE", 0);
        }
      }
    }
  } finally {
    clearTimeout(minuteurEcheance);
    clearTimeout(minuteurReveil);
    if (etat.reveil) maj({ reveil: false });
  }
}

async function executer(
  c: AbortController,
  sessionId: string,
  id: string,
  question: string,
  regeneration = false,
  cible = "",
  renvoi = false,
  piiConfirmee = false,
): Promise<void> {
  const suivi: SuiviEssais = { essais: 0 };
  let ouvert = false;
  let termine = false;
  const panne = (code: string) => {
    termine = true;
    majEnvoi(id, (e) => (code === "FLUX_INTERROMPU" && estReprise(e) ? retraitDeReprise(e) : { ...e, phase: "termine", codePanne: code }));
  };
  try {
    const flux = regeneration
      ? await regenererReponse(sessionId, cible, c.signal)
      : await ouvrirEnvoi(c, sessionId, id, question, suivi, renvoi, piiConfirmee);
    if (c.signal.aborted) {
      void flux.cancel().catch(() => undefined);
      return;
    }
    ouvert = true;
    majEnvoi(id, (e) => ({ ...e, ouvert: true }));
    // Question enregistrée (le flux ne s'ouvre qu'après) : la liste de la barre latérale est relue en arrière-plan.
    actualiserListe();
    // Question acceptée par le serveur : la Session n'est plus « en attente ».
    if (etat.sessionEnAttente === sessionId) maj({ sessionEnAttente: null });
    for await (const ev of lireEvenements(flux, c.signal)) {
      if (c.signal.aborted) return;
      // Après `retrait`, aucun jeton tardif n'est gardé : le texte d'une Réponse retirée n'est jamais conservé à l'écran.
      if (ev.nom === "jeton") majEnvoi(id, (e) => (e.retiree ? e : { ...e, texte: e.texte + ev.texte }));
      // Étape `reprise` : le texte refusé et ses Sources sont effacés ; les jetons suivants forment la nouvelle Réponse.
      else if (ev.nom === "etape")
        majEnvoi(id, (e) => ({ ...e, etapes: [...e.etapes, ev], ...(ev.etape === "reprise" ? { texte: "", sources: null } : {}) }));
      else if (ev.nom === "retrait") majEnvoi(id, (e) => ({ ...e, retiree: true, motifRetrait: ev.motif, texte: "" })); // texte remplacé par le bandeau (story 5.8)
      else if (ev.nom === "fin") {
        termine = true;
        majEnvoi(id, (e) => {
          const retiree = e.retiree || ev.statut === "retiree";
          return { ...e, phase: "termine", fin: ev, retiree, texte: retiree ? "" : e.texte };
        });
        actualiserListe(); // `maj_le` avance à la finalisation de la Réponse
      } else if (ev.nom === "erreur") {
        // Panne ou refus : message par code ; `REFUS_GARDE_FOU` s'affiche comme le refus HTTP (bandeau, « Reformuler », story 5.3).
        if (ev.code === "RATE_LIMITED") signalerLimite(ev.retryAfter ?? undefined);
        panne(ev.code);
      }
      else if (ev.nom === "sources") majEnvoi(id, (e) => ({ ...e, sources: [...ev.cours, ...ev.web] })); // cours puis web
      // `fin` et `erreur` terminent la réponse : la lecture s'arrête (le lecteur ferme le flux), aucun jeton tardif.
      if (termine) break;
    }
    if (c.signal.aborted) return;
    if (!termine) panne("FLUX_INTERROMPU"); // flux fermé sans `fin` ni `erreur`
  } catch (e) {
    if (c.signal.aborted) return;
    // Limite par minute (jamais rejouée) : bandeau et décompte au-dessus du compositeur ; la question est remise comme pour tout échec avant le flux.
    if (!ouvert && e instanceof ErreurApi && e.code === "RATE_LIMITED") signalerLimite(e.retryAfter);
    // Régénération : aucune question à remettre dans le compositeur, l'échec est affiché à la place de la nouvelle Réponse.
    const rejouee = !regeneration && (renvoi || suivi.essais > 1);
    if (!ouvert && regeneration) panne(codeDe(e));
    // Renvoi ou rejeu : la question est (peut-être) déjà enregistrée. Un 409 garde l'état de panne avec un message neutre,
    // un 401 affiche « Se reconnecter » : ni bulle retirée ni question remise dans le compositeur.
    else if (!ouvert && rejouee && e instanceof ErreurApi && e.status === 409 && e.code === "REQUETE_INVALIDE") panne("QUESTION_EN_COURS");
    else if (!ouvert && rejouee && codeDe(e) === "CONNEXION_EXPIREE") panne("CONNEXION_EXPIREE");
    // Données personnelles détectées (422, rien d'enregistré, story 5.4) : bulle retirée, question dans le compositeur, dialogue.
    else if (!ouvert && !regeneration && codeDe(e) === "PII_CONFIRMATION_REQUISE") demanderConfirmationPii(c, sessionId, id, question);
    // Refus de garde-fou (422, rien d'enregistré) : la bulle reste, le bandeau « Reformuler » prend la place de la Réponse (story 5.3).
    else if (!ouvert && estRefus(codeDe(e))) panne(codeDe(e)); // garde-fou ou hors cadre
    else if (!ouvert && CODES_RENVOYABLES.has(codeDe(e))) panne(codeDe(e)); // question conservée dans la bulle, « Renvoyer »
    else if (!ouvert) echecAvantFlux(c, sessionId, id, question, codeDe(e));
    else panne("FLUX_INTERROMPU");
  }
}

function demarrerFlux(sessionId: string, question: string, neuve: boolean): void {
  const c = new AbortController();
  controleur = c;
  const meme = etat.sessionId === sessionId;
  const id = nouvelUuid();
  maj({
    sessionId,
    envois: [
      ...(meme ? etat.envois : []),
      { clientMessageId: id, question, phase: "en_cours", texte: "", fin: null, etapes: [], sources: null, codePanne: null, retiree: false },
    ],
    echec: null,
    sessionNeuve: neuve ? sessionId : meme ? etat.sessionNeuve : null,
  });
  void executer(c, sessionId, id, question);
}

/**
 * Envoi depuis l'Accueil : crée la Session (ou réutilise celle d'un envoi précédent resté sans question
 * acceptée : jamais de seconde Session), lance le flux, puis navigue. `estMonte` : l'Accueil est-il encore
 * à l'écran après la création ? Sinon rien n'est lancé (la Session reste réutilisable).
 */
export async function envoyerDepuisAccueil(
  question: string,
  naviguer: (chemin: string) => void,
  estMonte: () => boolean = () => true,
): Promise<ResultatEnvoiLocal> {
  // Un flux lancé depuis l'Accueil dont la page de Session n'a jamais été montée (navigation interrompue)
  // est abandonné ici : il ne bloque pas l'envoi suivant.
  if (envoiEnCours() && etat.sessionId !== null && !attachees.has(etat.sessionId)) abandonner(etat.sessionId);
  if (envoiEnCours()) return { ok: false, code: "ENVOI_EN_COURS" };
  let sessionId = etat.sessionEnAttente;
  if (!sessionId) {
    try {
      sessionId = (await creerSession()).id;
    } catch (e) {
      return { ok: false, code: codeDe(e) };
    }
    maj({ sessionEnAttente: sessionId });
  }
  // L'Accueil a disparu pendant la création : rien n'est lancé, la Session reste « en attente » (réutilisée).
  if (!estMonte()) return { ok: false, code: "ANNULE" };
  if (envoiEnCours()) return { ok: false, code: "ENVOI_EN_COURS" };
  demarrerFlux(sessionId, question, true);
  naviguer(`/session/${sessionId}`);
  return { ok: true };
}

/** Envoi depuis une Session existante. Un échec avant le flux arrive ensuite par `echec`. */
export function envoyerDansSession(sessionId: string, question: string): ResultatEnvoiLocal {
  if (envoiEnCours()) return { ok: false, code: "ENVOI_EN_COURS" };
  demarrerFlux(sessionId, question, false);
  return { ok: true };
}

/**
 * Régénère la Réponse `messageId` (la dernière de la Session) : même flux que l'envoi, sans nouvelle question (story 3.12).
 * Un seul flux à la fois (double clic : un seul POST) ; les régénérations déjà échouées sont oubliées.
 */
export function regenererDansSession(sessionId: string, messageId: string): ResultatEnvoiLocal {
  if (envoiEnCours()) return { ok: false, code: "ENVOI_EN_COURS" };
  const c = new AbortController();
  controleur = c;
  const meme = etat.sessionId === sessionId;
  const id = nouvelUuid();
  const conserves = (meme ? etat.envois : []).filter((e) => !(e.remplaceMessageId && e.codePanne !== null));
  maj({
    sessionId,
    envois: [
      ...conserves,
      {
        clientMessageId: id,
        question: "",
        phase: "en_cours",
        texte: "",
        fin: null,
        etapes: [],
        sources: null,
        codePanne: null,
        retiree: false,
        remplaceMessageId: messageId,
      },
    ],
    echec: null,
    sessionNeuve: meme ? etat.sessionNeuve : null,
  });
  void executer(c, sessionId, id, "", true, messageId);
  return { ok: true };
}

/**
 * Arrête la génération en cours (story 3.13) : le texte déjà reçu est conservé, la lecture est interrompue
 * (`AbortController`, le serveur détecte la fermeture de la connexion) et l'envoi est marqué `interrompue`.
 * Retourne faux quand aucune génération n'est en cours.
 */
export function arreterGeneration(): boolean {
  const c = controleur;
  if (c === null || !envoiEnCours()) return false;
  const arreter = (e: EnvoiLocal): EnvoiLocal => (estReprise(e) ? retraitDeReprise(e) : { ...e, phase: "termine", interrompue: true });
  maj({ envois: etat.envois.map((e) => (e.phase === "en_cours" ? arreter(e) : e)), reveil: false });
  c.abort();
  return true;
}

/**
 * « Renvoyer » (story 3.13) : renvoie la question de cet envoi avec le MÊME `client_message_id` et le même contenu ;
 * le serveur réutilise la question enregistrée (aucun doublon) ou rejoue la Réponse déjà écrite. Seulement pour un
 * envoi de question (pas une régénération), terminé, et quand aucun flux n'est en cours.
 */
export function renvoyerDansSession(sessionId: string, clientMessageId: string): ResultatEnvoiLocal {
  if (envoiEnCours()) return { ok: false, code: "ENVOI_EN_COURS" };
  const e = etat.envois.find((x) => x.clientMessageId === clientMessageId);
  if (etat.sessionId !== sessionId || !e || e.remplaceMessageId) return { ok: false, code: "REQUETE_INVALIDE" };
  const c = new AbortController();
  controleur = c;
  maj({
    envois: etat.envois.map((x) =>
      x === e
        ? { ...e, phase: "en_cours", texte: "", fin: null, etapes: [], sources: null, codePanne: null, retiree: false, motifRetrait: null, interrompue: false, ouvert: false }
        : x,
    ),
    echec: null,
  });
  void executer(c, sessionId, clientMessageId, e.question, false, "", true, e.piiConfirmee === true);
  return { ok: true };
}

/**
 * Oublie les envois locaux d'une Session quand plus aucun flux n'est en cours : l'historique relu depuis l'API les
 * remplace (régénération échouée dont l'état serveur diffère de l'écran). Sans effet pendant un flux.
 */
export function oublierEnvois(sessionId: string): void {
  if (etat.sessionId !== sessionId || envoiEnCours()) return;
  maj({ envois: [], sessionNeuve: null });
}

/**
 * « Reformuler » (story 5.3) : retire la question refusée par un garde-fou (bulle et bandeau) et rend son texte tel quel, pour
 * le replacer dans le compositeur. La Session « en attente » (créée depuis l'Accueil) n'est pas touchée : elle est réutilisée
 * à l'envoi suivant. Nul si cet envoi n'existe plus ou n'a pas été refusé.
 */
export function reformulerRefus(sessionId: string, clientMessageId: string): string | null {
  const e = etat.envois.find((x) => x.clientMessageId === clientMessageId);
  if (etat.sessionId !== sessionId || !e || !estRefus(e.codePanne) || e.remplaceMessageId) return null;
  maj({ envois: etat.envois.filter((x) => x !== e) });
  return e.question;
}

/**
 * « Modifier » (story 5.4) : ferme le dialogue sans rien envoyer ; la question est déjà dans le compositeur. Sans effet si la
 * confirmation n'est plus celle-là.
 */
export function annulerConfirmationPii(cle: number): void {
  if (etat.confirmationPii?.cle !== cle) return;
  maj({ confirmationPii: null });
}

/**
 * « Envoyer quand même » (story 5.4) : renvoie la MÊME question avec le MÊME `client_message_id` et `pii_confirmee = true` ; la bulle
 * réapparaît et le flux suit. La Session créée est réutilisée. Un `RATE_LIMITED` à la confirmation donne le bandeau de la story 5.3 :
 * la question revient dans le compositeur (échec avant le flux). Renvoie la question (à retirer du compositeur par l'appelant) ou un code.
 */
export function confirmerEnvoiPii(cle: number): { ok: true; question: string } | { ok: false; code: string } {
  const confirmation = etat.confirmationPii;
  if (confirmation === null || confirmation.cle !== cle) return { ok: false, code: "REQUETE_INVALIDE" };
  if (envoiEnCours()) return { ok: false, code: "ENVOI_EN_COURS" };
  const { sessionId, clientMessageId, question } = confirmation;
  const c = new AbortController();
  controleur = c;
  const meme = etat.sessionId === sessionId;
  maj({
    sessionId,
    envois: [
      ...(meme ? etat.envois : []),
      { clientMessageId, question, phase: "en_cours", texte: "", fin: null, etapes: [], sources: null, codePanne: null, retiree: false, piiConfirmee: true },
    ],
    echec: null,
    confirmationPii: null,
    sessionNeuve: meme ? etat.sessionNeuve : null,
  });
  void executer(c, sessionId, clientMessageId, question, false, "", false, true);
  return { ok: true, question };
}

/** La limite par minute est-elle en cours (décompte non terminé) ? */
export function limiteEnvoiActive(): boolean {
  return etat.limite !== null && etat.limite.finA > Date.now();
}

/** L'échec a été repris par un écran (question remise dans le compositeur). */
export function acquitterEchec(cle: number, libererSession = false): void {
  if (etat.echec?.cle !== cle) return;
  const libere = libererSession && etat.sessionEnAttente === etat.echec.sessionId;
  maj({ echec: null, ...(libere ? { sessionEnAttente: null } : {}) });
}

/** Annule le flux de cette Session et oublie ses envois locaux ; la Session « en attente » est abandonnée. */
function abandonner(sessionId: string): void {
  if (etat.sessionId !== sessionId) return;
  controleur?.abort();
  controleur = null;
  maj({ sessionId: null, envois: [], echec: null, sessionNeuve: null, sessionEnAttente: null, reveil: false, confirmationPii: null });
}

/** La page de cette Session est à l'écran : le flux en cours lui appartient. */
export function attacherSession(sessionId: string): void {
  const t = detachements.get(sessionId);
  if (t !== undefined) clearTimeout(t);
  detachements.delete(sessionId);
  const a = adoptions.get(sessionId);
  if (a !== undefined) clearTimeout(a);
  adoptions.delete(sessionId);
  const p = adoptionsPii.get(sessionId);
  if (p !== undefined) clearTimeout(p);
  adoptionsPii.delete(sessionId);
  attachees.add(sessionId);
}

/**
 * La page de cette Session est démontée : le flux est annulé et les envois locaux sont oubliés (la
 * conversation sera relue depuis l'API). Différé d'un tour d'horloge : un démontage suivi d'un remontage
 * immédiat (double rendu des effets en développement) ne coupe pas le flux.
 */
export function detacherSession(sessionId: string): void {
  attacherSession(sessionId);
  attachees.delete(sessionId);
  detachements.set(
    sessionId,
    setTimeout(() => {
      detachements.delete(sessionId);
      abandonner(sessionId);
    }, 0),
  );
}

/**
 * L'Accueil est démonté : si la navigation vers la page de Session n'aboutit pas (autre lien, retour arrière),
 * le flux lancé depuis l'Accueil est annulé et nettoyé après `delaiAdoptionMs` ; `envoiEnCours()` redevient faux.
 */
export function accueilDemonte(): void {
  const confirmation = etat.confirmationPii;
  if (confirmation !== null && !attachees.has(confirmation.sessionId) && !adoptionsPii.has(confirmation.sessionId)) {
    // Aucun dialogue périmé au retour sur l'Accueil : la page de Session a `delaiAdoptionMs` pour l'adopter (navigation en cours).
    const { sessionId: session, cle } = confirmation;
    adoptionsPii.set(
      session,
      setTimeout(() => {
        adoptionsPii.delete(session);
        if (!attachees.has(session) && etat.confirmationPii?.cle === cle) maj({ confirmationPii: null });
      }, delaiAdoptionMs),
    );
  }
  const sessionId = etat.sessionId;
  if (sessionId === null || attachees.has(sessionId) || !envoiEnCours()) return;
  adoptions.set(
    sessionId,
    setTimeout(() => {
      adoptions.delete(sessionId);
      if (!attachees.has(sessionId)) abandonner(sessionId);
    }, delaiAdoptionMs),
  );
}

/** Pour les tests : annule tout et revient à l'état de repos. */
export function reinitialiserEnvoi(): void {
  controleur?.abort();
  controleur = null;
  detachements.forEach((t) => clearTimeout(t));
  detachements.clear();
  adoptions.forEach((t) => clearTimeout(t));
  adoptions.clear();
  adoptionsPii.forEach((t) => clearTimeout(t));
  adoptionsPii.clear();
  attachees.clear();
  delaiAdoptionMs = 5000;
  compteurEchec = 0;
  compteurLimite = 0;
  compteurPii = 0;
  etat = ETAT_INITIAL;
  abonnes.forEach((rappel) => rappel());
}
