"use client";

import { Fragment, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type Ref } from "react";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";
import { Button } from "@/components/ui/button";
import { AccesRefuse } from "@/components/acces-refuse";
import { ActionsReponse } from "@/components/chat/actions-reponse";
import { BandeauReveilEnvoi } from "@/components/chat/bandeau-reveil-envoi";
import { Composer, envoiReussi, pointeurFin, type ErreurCompositeur, type SurEnvoyer } from "@/components/chat/composer";
import { BannerGuardrail } from "@/components/chat/banner-guardrail";
import { Message } from "@/components/chat/message";
import { Reponse } from "@/components/chat/reponse";
import { useBrouillon } from "@/components/chat/use-brouillon";
import { AnnonceRecherche, BoutonRenvoyer, EnvoiEnDirect, MessageAveu, MessageErreurEnvoi, NoteInformation, estEnAttente, type ActionsPanne } from "@/components/chat/envoi-en-direct";
import { DialoguePii } from "@/components/chat/dialogue-pii";
import { useConversation } from "@/components/chat/use-conversation";
import { useEnLigne } from "@/components/chat/use-en-ligne";
import { abonnerEtatAttente, lireEtatAttente } from "@/lib/api/client";
import { dormir } from "@/lib/sessions/attente";
import { supprimerBrouillon } from "@/lib/brouillons";
import { signalerSessionIntrouvable } from "@/lib/sessions/liste";
import { useDecalageClavier } from "@/components/chat/use-decalage-clavier";
import { useEchecEnvoi, useEtatEnvoi } from "@/components/chat/use-envoi";
import { useLimiteEnvoi } from "@/components/chat/use-limite";
import { ZoneMessages } from "@/components/chat/zone-messages";
import { FournisseurPanneau } from "@/components/sources/contexte-sources";
import { PanneauExtrait } from "@/components/sources/panneau-extrait";
import type { SourceCiteeFlux } from "@/lib/sse/evenements";
import { coucheOuverte, echapIgnore } from "@/lib/couches";
import { TEXTES_ACTIONS, TEXTES_ENVOI, TEXTES_PANNES, TEXTES_SESSION, messagePourCode } from "@/lib/messages";
import type { Evaluation, MessageSession } from "@/lib/sessions/api";
import { DELAIS_RELECTURE_MS, ciblesSupplantees, derniereReponseLocale, reduireHistorique } from "@/lib/sessions/conversation";
import {
  arreterGeneration,
  attacherSession,
  detacherSession,
  envoiEnCours,
  envoyerDansSession,
  lireEtatEnvoi,
  oublierEnvois,
  reformulerRefus,
  regenererDansSession,
  renvoyerDansSession,
  type EnvoiLocal,
} from "@/lib/sessions/envoi";
import { cn } from "@/lib/utils";
import { estRefus } from "@/lib/sessions/refus";

const AUCUNE_SOURCE: readonly SourceCiteeFlux[] = [];

/** Le serveur a déjà une Réponse à cette question (dernier message utilisateur de même contenu, suivi d'une Réponse). */
function reponseApresQuestion(items: readonly MessageSession[], question: string): boolean {
  for (let i = items.length - 1; i >= 0; i--) {
    if (items[i].role === "utilisateur") return items[i].contenu === question && i < items.length - 1;
  }
  return false;
}
const AUCUN_ENVOI: readonly EnvoiLocal[] = [];

const LIEN =
  "inline-flex min-h-touch items-center gap-2 text-accent-ink underline underline-offset-2 outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring";

function Squelettes({ zone }: { zone: Ref<HTMLDivElement> }) {
  return (
    <div
      ref={zone}
      role="status"
      tabIndex={-1}
      aria-label={TEXTES_SESSION.chargement}
      className="flex flex-col gap-6 outline-none"
    >
      <div aria-hidden="true" className="pulse-lent ml-auto h-10 w-[60%] rounded-lg bg-border" />
      <div aria-hidden="true" className="flex flex-col gap-2">
        {["w-full", "w-full", "w-[70%]"].map((largeur, i) => (
          <div key={i} className={cn("pulse-lent h-4 rounded-md bg-border", largeur)} />
        ))}
      </div>
      <div aria-hidden="true" className="pulse-lent ml-auto h-10 w-[45%] rounded-lg bg-border" />
    </div>
  );
}

export type PropsVueSession = {
  sessionId: string;
  /** Gestionnaire d'envoi (même contrat que `VueAccueil`) ; par défaut l'envoi réel (story 3.5). */
  surEnvoyer?: SurEnvoyer;
  erreur?: ErreurCompositeur;
};

// Conversation d'une Session : chargement depuis l'API, liste des messages, envois locaux (question et
// Réponse en direct) et compositeur ancré en bas, avec un brouillon propre à la Session. À monter avec
// `key={sessionId}`. Le démontage annule le flux en cours.
export function VueSession({ sessionId, surEnvoyer, erreur = null }: PropsVueSession) {
  // Session créée par l'envoi depuis l'Accueil : conversation vide par construction, rien à charger.
  const [neuve] = useState(() => lireEtatEnvoi().sessionNeuve === sessionId);
  const { etat, messages, codeErreur, curseur, precedents, reessayer, relire, adopter, chargerPrecedents } = useConversation(
    sessionId,
    neuve,
  );
  const { texte, changer } = useBrouillon(sessionId);
  const envoi = useEtatEnvoi();
  const decalage = useDecalageClavier();
  const enLigne = useEnLigne();
  const limite = useLimiteEnvoi();
  const attenteGlobale = useSyncExternalStore(abonnerEtatAttente, lireEtatAttente, () => "repos" as const);
  const [enCours, setEnCours] = useState(false);
  const verrou = useRef(false);
  const { codeEchec, effacerEchec } = useEchecEnvoi(sessionId, texte, changer, enCours);
  const envois = useMemo(() => (envoi.sessionId === sessionId ? envoi.envois : AUCUN_ENVOI), [envoi, sessionId]);
  // Un flux en cours (de n'importe quelle Session) bloque l'envoi : le compositeur reflète l'état global.
  const enGeneration = envoi.envois.some((e) => e.phase === "en_cours");
  const [codeRefus, setCodeRefus] = useState<string | null>(null);
  // Change à chaque fragment reçu : la zone des messages suit alors la Réponse tant que l'Étudiant n'est pas remonté.
  const contenuLocal = envois.reduce((n, e) => n + e.texte.length + (e.phase === "termine" ? 1 : 0), 0);

  useEffect(() => {
    attacherSession(sessionId);
    return () => detacherSession(sessionId);
  }, [sessionId]);

  const titre = useRef<HTMLHeadingElement>(null);

  // Historique par pages (story 4.2). La conversation s'ouvre positionnée en bas ; « Afficher les messages précédents »
  // ajoute la page antérieure AU-DESSUS en gardant le premier message visible à la même place (ancrage sur son nœud).
  const conteneur = useRef<HTMLDivElement>(null);
  const ancre = useRef<{ noeud: Element; haut: number; premierId: string | null } | null>(null);
  const positionne = useRef(false);
  useLayoutEffect(() => {
    if (etat !== "ok" || positionne.current || messages.length === 0) return;
    positionne.current = true;
    window.scrollTo({ top: document.documentElement.scrollHeight, behavior: "auto" });
  }, [etat, messages.length]);
  useLayoutEffect(() => {
    const a = ancre.current;
    if (!a) return;
    if (precedents === "erreur") {
      ancre.current = null;
      return;
    }
    if (messages[0]?.id === a.premierId) {
      if (precedents === "repos") ancre.current = null; // rien d'ajouté (page déjà connue) : plus rien à ancrer
      return;
    }
    ancre.current = null;
    if (!a.noeud.isConnected) return;
    const decalage = a.noeud.getBoundingClientRect().top - a.haut;
    if (decalage !== 0) window.scrollTo(window.scrollX, window.scrollY + decalage);
  }, [messages, precedents]);
  const [anciens, setAnciens] = useState(0);
  const afficherPrecedents = () => {
    setAnciens((n) => n + 1);
    const noeud = conteneur.current?.querySelector("section > *") ?? null;
    ancre.current = noeud ? { noeud, haut: noeud.getBoundingClientRect().top, premierId: messages[0]?.id ?? null } : null;
    void chargerPrecedents();
  };
  // Le bouton disparaît avec le dernier curseur : le focus ne reste pas sur un élément retiré.
  const avaitPrecedents = useRef(false);
  useEffect(() => {
    if (avaitPrecedents.current && curseur === null) titre.current?.focus({ preventScroll: true });
    avaitPrecedents.current = curseur !== null;
  }, [curseur]);

  // Dernière question sans Réponse visible (génération en cours ailleurs, avant 5 minutes) : note fixe et « Actualiser ».
  const [actualisation, setActualisation] = useState<"repos" | "occupe" | "echec">("repos");
  const actualiser = async () => {
    setActualisation("occupe");
    const items = await relire();
    if (signalArret.current?.signal.aborted) return;
    if (items === null) return setActualisation("echec");
    adopter(items);
    setActualisation("repos");
  };
  // Réponses visibles de l'historique (une seule par question) et remplacements par les régénérations locales (story 3.12).
  const { elements } = useMemo(() => reduireHistorique(messages), [messages]);
  const supplantees = ciblesSupplantees(envois);
  const derniereLocale = derniereReponseLocale(envois);

  // Une régénération échouée peut avoir laissé un message `erreur` dont l'identifiant est inconnu de l'écran (l'événement
  // `erreur` ne le porte pas) : la conversation est relue ; si le serveur a bien un message plus récent, l'historique
  // relu remplace les envois locaux (la Réponse précédente reste affichée, suivie du message d'erreur). Relecture
  // retentée (DELAIS_RELECTURE_MS) si elle échoue ou si rien n'a encore changé ; jamais deux relectures en parallèle.
  const enRelecture = useRef(new Set<string>());
  const minuteurs = useRef(new Set<ReturnType<typeof setTimeout>>());
  useEffect(() => {
    const en = minuteurs.current;
    return () => en.forEach((t) => clearTimeout(t));
  }, []);
  // Annulation commune (démontage, changement de Session) : relectures, pauses et régénération après arrêt s'interrompent.
  const signalArret = useRef<AbortController | null>(null);
  useEffect(() => {
    const ac = new AbortController();
    signalArret.current = ac;
    return () => ac.abort();
  }, []);
  useEffect(() => {
    // À relire : régénération échouée ou arrêtée ; envoi renvoyé refusé en 409 (la question est déjà prise en charge).
    const echouee = envois.find(
      (e) =>
        !enRelecture.current.has(e.clientMessageId) &&
        (e.remplaceMessageId
          ? e.interrompue === true || (e.codePanne !== null && e.codePanne !== "CONNEXION_EXPIREE")
          : e.codePanne === "QUESTION_EN_COURS"),
    );
    if (!echouee) return;
    const id = echouee.clientMessageId;
    enRelecture.current.add(id); // reste marquée une fois terminée : une même panne n'est relue qu'une fois
    const essayer = (n: number) => {
      void relire().then((items) => {
        if (signalArret.current?.signal.aborted) return;
        // Envoi déjà oublié (autre relecture adoptée) : rien à faire.
        if (!lireEtatEnvoi().envois.some((e) => e.clientMessageId === id)) return;
        if (items !== null && !envoiEnCours()) {
          const dernier = items.filter((m) => m.role === "assistant").at(-1)?.id ?? null;
          const pret = echouee.remplaceMessageId
            ? dernier !== null && dernier !== echouee.remplaceMessageId
            : reponseApresQuestion(items, echouee.question);
          if (pret) {
            adopter(items);
            oublierEnvois(sessionId);
            return;
          }
        }
        // Échec de relecture, ou rien de plus récent côté serveur (pas encore finalisé ?) : nouvel essai espacé.
        if (n < DELAIS_RELECTURE_MS.length) {
          const t = setTimeout(() => {
            minuteurs.current.delete(t);
            essayer(n + 1);
          }, DELAIS_RELECTURE_MS[n]);
          minuteurs.current.add(t);
        }
      });
    };
    essayer(0);
  }, [envois, relire, adopter, sessionId]);

  // Écran périmé (évaluation refusée en 404 ou 409) : conversation relue, historique adopté, envois locaux oubliés.
  const resynchroniser = () => {
    void relire().then((items) => {
      if (items === null || envoiEnCours()) return;
      adopter(items);
      oublierEnvois(sessionId);
    });
  };

  // Évaluations affichées par message : retenues ici car la rangée est démontée pendant une génération.
  const [evaluations, setEvaluations] = useState<Record<string, Evaluation | null>>({});
  const surEvaluation = (messageId: string, valeur: Evaluation | null) => setEvaluations((p) => ({ ...p, [messageId]: valeur }));
  // Après « Régénérer » : le focus attend la rangée de la nouvelle Réponse (en attendant, il est sur le titre).
  const [focusRegen, setFocusRegen] = useState(false);

  const regenerer = (cible: string) => {
    const r = regenererDansSession(sessionId, cible);
    if (r.ok) {
      setFocusRegen(true);
      // La rangée disparaît pendant la génération : le focus ne reste pas sur un bouton retiré (sans défilement).
      titre.current?.focus({ preventScroll: true });
    }
    return r;
  };
  // Rangée d'actions (copier, régénérer, pouces) : jamais pendant une génération ; « Régénérer » seulement sur la dernière Réponse.
  const rangee = (a: { messageId: string; texte: string; complete: boolean; evaluation?: MessageSession["evaluation"]; cible: string | null }) =>
    enGeneration ? null : (
      <ActionsReponse
        key={a.messageId}
        sessionId={sessionId}
        messageId={a.messageId}
        texte={a.texte}
        complete={a.complete}
        evaluationInitiale={a.messageId in evaluations ? evaluations[a.messageId] : (a.evaluation ?? null)}
        cibleRegeneration={a.cible}
        surRegenerer={regenerer}
        surEvaluation={surEvaluation}
        surEchecConnu={resynchroniser}
        prendreFocus={focusRegen && a.cible !== null}
        surFocusPris={() => setFocusRegen(false)}
      />
    );
  const rangeeEnvoi = (e: EnvoiLocal, masquee: boolean) => {
    // Réponse retirée (story 5.8) : ni copier, ni pouces, ni « Régénérer » (proposé par aucun bandeau).
    if (masquee || e.fin === null || e.codePanne !== null || e.retiree) return null;
    const ok = e.fin.statut === "ok" && e.fin.issue !== "AUCUNE_SOURCE_FIABLE" && !e.retiree && e.texte !== "";
    return rangee({ messageId: e.fin.messageId, texte: e.texte, complete: ok, cible: derniereLocale === e ? e.fin.messageId : null });
  };

  // Échap arrête la génération sur ordinateur, SEULEMENT si aucune couche (menu, dialogue, feuille, panneau d'extrait,
  // tiroir) n'est ouverte (UX-DR66) et si l'événement n'a pas déjà été traité par une couche (`defaultPrevented`).
  useEffect(() => {
    if (!enGeneration) return;
    const surTouche = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || echapIgnore(e)) return;
      if (coucheOuverte() || !pointeurFin()) return;
      e.preventDefault();
      arreterGeneration();
    };
    document.addEventListener("keydown", surTouche);
    return () => document.removeEventListener("keydown", surTouche);
  }, [enGeneration]);

  // « Renvoyer » (même `client_message_id`) et « Régénérer » après un arrêt (cible résolue par une relecture de la
  // conversation : le flux interrompu n'a pas porté l'identifiant de la Réponse enregistrée par le serveur).
  const [apresArret, setApresArret] = useState<Record<string, string>>({}); // envoi interrompu -> message régénéré
  const [occupePanne, setOccupePanne] = useState(false);
  const renvoyer = (e: EnvoiLocal) => {
    const r = renvoyerDansSession(sessionId, e.clientMessageId);
    setCodeRefus(r.ok ? null : r.code);
    if (r.ok) titre.current?.focus({ preventScroll: true });
  };
  const regenererApresArret = async (e: EnvoiLocal) => {
    const ac = signalArret.current;
    if (!ac) return;
    setOccupePanne(true);
    try {
      let cible: string | null = null;
      for (let n = 0; n <= DELAIS_RELECTURE_MS.length && cible === null; n++) {
        const items = await relire();
        if (ac.signal.aborted) return;
        const dernier = items === null ? undefined : items[items.length - 1];
        if (dernier && dernier.role === "assistant") cible = dernier.id;
        else if (n < DELAIS_RELECTURE_MS.length) await dormir(DELAIS_RELECTURE_MS[n], ac.signal);
      }
      // Démonté ou changé de Session entre-temps : plus rien n'est lancé.
      if (ac.signal.aborted || lireEtatEnvoi().sessionId !== sessionId) return;
      if (cible === null) return setCodeRefus("REGENERATION_IMPOSSIBLE");
      const r = regenerer(cible);
      setCodeRefus(r.ok ? null : r.code);
      if (r.ok) setApresArret((p) => ({ ...p, [e.clientMessageId]: cible as string }));
    } catch {
      // Pause annulée (démontage, changement de Session) : rien à faire.
    } finally {
      if (!ac.signal.aborted) setOccupePanne(false);
    }
  };
  const dernierEnvoi = envois[envois.length - 1] ?? null;
  // « Reformuler » (refus de garde-fou, story 5.3) : la question est replacée telle quelle dans le compositeur (avant une éventuelle
  // nouvelle saisie), focus dans le champ ; bulle et bandeau disparaissent ; la Session est conservée pour l'envoi suivant.
  const [focusCompositeur, setFocusCompositeur] = useState(0);
  const reformuler = (e: EnvoiLocal) => {
    const question = reformulerRefus(sessionId, e.clientMessageId);
    if (question === null) return;
    changer(texte.trim() === "" ? question : `${question}\n${texte}`);
    setFocusCompositeur((n) => n + 1);
  };
  // « Reformuler » après un retrait (story 5.8) : la question est replacée dans le compositeur (focus, texte conservé) ; rien n'est
  // supprimé ni masqué (bulle et bandeau restent) ; l'envoi suivant porte un NOUVEAU `client_message_id` (comme toute question).
  const replacerQuestion = (question: string) => {
    changer(texte.trim() === "" ? question : `${question}
${texte}`);
    setFocusCompositeur((n) => n + 1);
  };
  // Question d'un envoi local ; une régénération n'en porte pas : dernière question locale, sinon dernière de l'historique chargé.
  const questionDe = (e: EnvoiLocal): string => {
    if (e.question !== "") return e.question;
    const locale = [...envois].reverse().find((x) => x.question !== "");
    if (locale) return locale.question;
    return [...messages].reverse().find((m) => m.role === "utilisateur")?.contenu ?? "";
  };
  const actionsPanne = (e: EnvoiLocal): ActionsPanne | undefined => {
    if (estRefus(e.codePanne) && !e.remplaceMessageId) return { reformuler: () => reformuler(e) };
    if (enGeneration) return undefined;
    // Question : sous la dernière Réponse locale. Régénération arrêtée : sous le dernier envoi seulement.
    const dernier = e.remplaceMessageId ? e.interrompue === true && dernierEnvoi === e : derniereLocale === e;
    if (!dernier) return undefined;
    if (e.retiree) {
      // Réponse retirée : « Reformuler » ou « Renvoyer » selon le motif (le bandeau choisit). « Renvoyer » rejoue la question avec le
      // même identifiant ; pour une régénération retirée, il régénère la Réponse retirée elle-même.
      const cible = e.fin?.messageId ?? null;
      return {
        reformuler: () => replacerQuestion(questionDe(e)),
        renvoyer: e.remplaceMessageId
          ? cible !== null
            ? () => setCodeRefus(regenerer(cible).ok ? null : "REGENERATION_IMPOSSIBLE")
            : undefined
          : () => renvoyer(e),
        occupe: occupePanne,
      };
    }
    return {
      renvoyer: e.remplaceMessageId
        ? () => setCodeRefus(regenerer(e.remplaceMessageId as string).ok ? null : "REGENERATION_IMPOSSIBLE")
        : () => renvoyer(e),
      regenerer: () => void regenererApresArret(e),
      occupe: occupePanne,
    };
  };
  // Réponse `erreur` ou `interrompue` rechargée de l'historique : pas d'identifiant d'envoi (l'API ne le renvoie pas), « Renvoyer »
  // passe par la régénération (même question, nouvelle Réponse) ; seulement sous la dernière Réponse de la Session.
  const renvoiHistorique = (cible: string | null) =>
    cible === null || enGeneration ? null : (
      <BoutonRenvoyer
        occupe={occupePanne}
        surClic={() => {
          const r = regenerer(cible);
          setCodeRefus(r.ok ? null : r.code);
        }}
      />
    );

  const surChangement = (valeur: string) => {
    effacerEchec();
    setCodeRefus(null);
    changer(valeur);
  };
  const zoneChargement = useRef<HTMLDivElement>(null);
  const aReessaye = useRef(false);

  // Après « Réessayer » (le bouton disparaît), le focus va à la région de chargement puis, à l'arrivée
  // de la conversation ou de l'erreur, au titre : jamais perdu sur <body>.
  useEffect(() => {
    if (!aReessaye.current) return;
    if (etat === "chargement" || etat === "expire") zoneChargement.current?.focus();
    else {
      aReessaye.current = false;
      titre.current?.focus();
    }
  }, [etat]);
  const relancer = () => {
    aReessaye.current = true;
    reessayer();
  };
  const charge = etat === "chargement" || etat === "expire";
  const compositeurBloque = etat !== "ok";

  const envoyer = async (question: string): Promise<boolean> => {
    if (verrou.current) return false;
    verrou.current = true;
    setEnCours(true);
    try {
      let refus: string | null = null;
      const ok = await envoiReussi(async () => {
        const r = await (surEnvoyer ?? ((q) => envoyerDansSession(sessionId, q)))(question);
        if (typeof r === "object" && r !== null && r.ok === false && "code" in r) refus = String(r.code);
        return r;
      });
      setCodeRefus(refus); // envoi refusé (flux déjà en cours…) : retour visible, saisie conservée
      return ok;
    } finally {
      verrou.current = false;
      setEnCours(false);
    }
  };

  // Écrans dédiés en cours de flux : compte désactivé (story 1.5) ; Session supprimée. Aucun brouillon n'est rejoué.
  const codeFatal =
    [...envois.map((e) => e.codePanne), codeEchec, codeRefus].find((c) => c === "COMPTE_DESACTIVE" || c === "SESSION_SUPPRIMEE") ?? null;
  const ecranIntrouvable = etat === "introuvable" || codeFatal === "SESSION_SUPPRIMEE";
  // Session d'autrui, supprimée, inconnue ou mal formée (story 4.2) : la barre latérale ne la marque plus active (et retire
  // sa ligne au prochain rechargement) et son brouillon de navigateur est supprimé (accès protégé par `lib/brouillons`).
  useEffect(() => {
    if (!ecranIntrouvable) return;
    signalerSessionIntrouvable(sessionId);
    try {
      supprimerBrouillon(sessionId);
    } catch {
      // stockage indisponible : rien à supprimer
    }
  }, [ecranIntrouvable, sessionId]);
  if (codeFatal === "COMPTE_DESACTIVE") return <AccesRefuse variante="desactive" />;

  if (ecranIntrouvable) {
    return (
      <div data-testid="vue-session" className="flex flex-col gap-4">
        <h1 className="display text-ink">{TEXTES_SESSION.titre}</h1>
        <p role="alert" className="body text-ink">
          {TEXTES_SESSION.introuvable}
        </p>
        <div>
          <Link href="/accueil" className={LIEN}>
            <ArrowLeft aria-hidden="true" className="size-4 shrink-0 [stroke-width:1.75]" />
            {TEXTES_SESSION.retourAccueil}
          </Link>
        </div>
      </div>
    );
  }

  return (
    <FournisseurPanneau repliFocus={() => titre.current} sessionId={sessionId}>
    <div
      data-testid="vue-session"
      className="flex min-h-[calc(100dvh-6.5rem)] flex-col min-[821px]:min-h-[calc(100dvh-3rem)]"
    >
      <h1 ref={titre} tabIndex={-1} className="sr-only outline-none">
        {TEXTES_SESSION.titre}
      </h1>
      <AnnonceRecherche actif={envois.some(estEnAttente)} />
      <div ref={conteneur} aria-busy={charge ? "true" : undefined} className="flex flex-1 flex-col gap-6 pb-6">
        {charge && <Squelettes zone={zoneChargement} />}
        {etat === "erreur" && (
          <div className="flex flex-wrap items-center gap-3">
            <p role="alert" className="body text-ink">
              {messagePourCode(codeErreur)}
            </p>
            <Button variant="secondary" onClick={relancer}>
              {TEXTES_SESSION.reessayer}
            </Button>
          </div>
        )}
        {etat === "ok" && curseur !== null && (
          <div className="flex flex-wrap items-center gap-3">
            <Button
              variant="secondary"
              onClick={afficherPrecedents}
              aria-disabled={precedents === "chargement" ? true : undefined}
              aria-busy={precedents === "chargement" ? true : undefined}
            >
              {precedents === "erreur" ? TEXTES_SESSION.reessayer : TEXTES_SESSION.messagesPrecedents}
            </Button>
            {precedents === "erreur" && (
              <p role="alert" className="body text-ink">
                {TEXTES_SESSION.messagesPrecedentsEchec}
              </p>
            )}
          </div>
        )}
        {etat === "ok" && (
          <ZoneMessages contenu={contenuLocal} nouveau={envois.length} anciens={anciens}>
            {elements.map((el, i) => {
              if (el.type === "question") {
                return (
                  <Message key={el.message.id} role="question">
                    {el.message.contenu}
                  </Message>
                );
              }
              const m = el.message;
              // Remplacée à l'écran par une régénération locale (la nouvelle s'écrit à sa place).
              if (el.ids.some((id) => supplantees.has(id))) return null;
              // « Régénérer » : dernière Réponse de la Session seulement, par son dernier message (peut être un `erreur` plus récent).
              const cible = derniereLocale === null && i === elements.length - 1 ? el.ids[el.ids.length - 1] : null;
              // Une seule action pour la même cible : sous une Réponse en erreur (ou suivie d'une erreur), « Renvoyer » remplace l'icône « Régénérer ».
              const derniere = cible !== null;
              // Question de cette Réponse : l'élément qui la précède dans l'historique.
              const questionAvant = (k: number): string => {
                const prec = elements[k - 1];
                return prec && prec.type === "question" ? prec.message.contenu : "";
              };
              const cibleRangee = el.erreurApres || m.statut === "erreur" ? null : cible;
              // Sujet sensible (story 5.5) : note rattachée à la Réponse rechargée (aria-describedby de son article).
              const noteSensible = m.statut === "ok" && m.sujet_sensible === true ? `note-sensible-${m.id}` : undefined;
              // Une Réponse sans texte conservé n'a rien à afficher ici (son état dédié relève de la story 3.13).
              const contenu =
                m.statut === "retiree" ? (
                  // Le texte d'une Réponse retirée ne quitte jamais le serveur : bandeau du `motif_retrait` (story 5.8), sans source ni
                  // action de Réponse ; « Reformuler » / « Renvoyer » seulement pour la DERNIÈRE question de la Session.
                  <Message role="reponse">
                    <BannerGuardrail
                      variante="retrait"
                      motif={m.motif_retrait}
                      surReformuler={derniere && !enGeneration ? () => replacerQuestion(questionAvant(i)) : undefined}
                      renvoyer={derniere && !enGeneration ? renvoiHistorique(cible) : undefined}
                    />
                  </Message>
                ) : m.issue === "AUCUNE_SOURCE_FIABLE" ? (
                  // Aveu rechargé depuis l'historique : même texte fixe qu'en direct, ni puce ni citation.
                  <MessageAveu noteId={noteSensible} actions={rangee({ messageId: m.id, texte: "", complete: false, cible: cibleRangee })} />
                ) : m.contenu === "" ? (
                  // Sans texte : `ok` vide n'affiche rien ; `erreur` et `interrompue` gardent leur message et « Régénérer ».
                  m.statut === "ok" ? null : (
                    <Message role="reponse">
                      {m.statut === "erreur" ? (
                        <MessageErreurEnvoi code="FLUX_INTERROMPU" />
                      ) : (
                        <p className="body text-ink">{TEXTES_ACTIONS.reponseInterrompue}</p>
                      )}
                      {rangee({ messageId: m.id, texte: "", complete: false, cible: cibleRangee })}
                      {m.statut === "erreur" && renvoiHistorique(cible)}
                    </Message>
                  )
                ) : (
                  // Même rendu Markdown assaini que la Réponse en direct (réponses ok, erreur ou interrompue) ; pouces et copie : `ok` seulement.
                  <Reponse
                    cle={m.id}
                    texte={m.contenu}
                    aboutie={m.statut === "ok"}
                    sources={m.sources ?? AUCUNE_SOURCE}
                    ouvertureWeb={m.statut === "ok" && m.decision === "web" && m.issue === "ok"}
                    webNonConsulte={m.statut === "ok" && m.web_non_consulte === true}
                    noteId={noteSensible}
                    actions={
                      <>
                        {m.statut === "interrompue" && <p className="body mt-3 text-ink-muted">{TEXTES_PANNES.generationInterrompue}</p>}
                        {m.statut === "erreur" && (
                          <div className="mt-3 flex flex-col gap-3">
                            <p className="label text-ink-muted">{TEXTES_PANNES.reponseInterrompue}</p>
                            <p role="alert" className="body text-ink">{TEXTES_PANNES.reponseInterrompueDetail}</p>
                          </div>
                        )}
                        {rangee({
                          messageId: m.id,
                          texte: m.contenu,
                          complete: m.statut === "ok",
                          evaluation: m.statut === "ok" ? m.evaluation : null,
                          cible: cibleRangee,
                        })}
                        {m.statut === "erreur" && renvoiHistorique(cible)}
                      </>
                    }
                  />
                );
              return (
                <Fragment key={m.id}>
                  {contenu}
                  {/* Sujet sensible (story 5.5) : note fixe sous la Réponse `ok` rechargée, après les groupes de sources et les actions,
                      jamais sur une Réponse retirée, interrompue ou en erreur ; elle ne masque pas la note du complément web. */}
                  {m.statut === "ok" && m.sujet_sensible === true && <NoteInformation id={`note-sensible-${m.id}`}>{TEXTES_ENVOI.sujetSensible}</NoteInformation>}
                  {el.erreurApres && (
                    <div className="flex flex-col gap-3">
                      <MessageErreurEnvoi code="FLUX_INTERROMPU" />
                      {renvoiHistorique(cible)}
                    </div>
                  )}
                </Fragment>
              );
            })}
            {envois.map((e) => {
              // Masquée par une régénération : la Réponse terminée (`fin`) ou interrompue (message résolu au moment de « Régénérer »).
              const regeneree = e.fin?.messageId ?? apresArret[e.clientMessageId];
              const masquee = regeneree !== undefined && supplantees.has(regeneree);
              return (
                <EnvoiEnDirect
                  key={e.clientMessageId}
                  envoi={e}
                  reponseMasquee={masquee}
                  actions={rangeeEnvoi(e, masquee)}
                  panne={actionsPanne(e)}
                />
              );
            })}
            {envois.length === 0 && messages.length > 0 && messages[messages.length - 1].role === "utilisateur" && (
              <div role="status" className="flex flex-wrap items-center gap-3">
                <p className="body text-ink-muted">{TEXTES_SESSION.reponseNonDisponible}</p>
                <Button variant="secondary" onClick={() => void actualiser()} aria-disabled={actualisation === "occupe" ? true : undefined}>
                  {TEXTES_SESSION.actualiser}
                </Button>
                {actualisation === "echec" && <p className="body text-ink">{TEXTES_SESSION.actualisationEchec}</p>}
              </div>
            )}
          </ZoneMessages>
        )}
      </div>

      <div
        data-testid="zone-compositeur"
        style={decalage ? { transform: `translateY(-${decalage}px)` } : undefined}
        className="sticky bottom-0 z-10 mt-auto bg-bg pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]"
      >
        <DialoguePii sessionId={sessionId} texte={texte} changer={changer} apres={() => setFocusCompositeur((n) => n + 1)} />
        {(codeEchec ?? codeRefus) !== null && <MessageErreurEnvoi code={(codeEchec ?? codeRefus) as string} />}
        {/* Région d'état permanente : un seul bandeau d'état à la fois, priorité hors ligne > limite par minute > réveil (hors ligne et limite sont dans le compositeur) ; pas de doublon avec le bandeau global de la story 1.3). */}
        <div role="status">{envoi.reveil && enLigne && limite.restant === null && attenteGlobale === "repos" && <BandeauReveilEnvoi />}</div>
        <Composer
          valeur={texte}
          surChangement={surChangement}
          surEnvoyer={envoyer}
          erreur={erreur ?? (codeEchec === "QUESTION_TROP_LONGUE" ? "QUESTION_TROP_LONGUE" : null)}
          envoiEnCours={enCours || compositeurBloque || enGeneration}
          enGeneration={enGeneration}
          surArreter={() => void arreterGeneration()}
          focusCle={focusCompositeur}
        />
      </div>
    </div>
    <PanneauExtrait />
    </FournisseurPanneau>
  );
}
