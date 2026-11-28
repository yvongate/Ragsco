import { useEffect, useState, type ReactNode } from "react";
import { Info, TriangleAlert } from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import { BannerGuardrail } from "@/components/chat/banner-guardrail";
import { Message } from "@/components/chat/message";
import { EtapesRecherche } from "@/components/chat/etapes-recherche";
import { Reponse } from "@/components/chat/reponse";
import { useEnLigne } from "@/components/chat/use-en-ligne";
import { signalerConnexionExpiree } from "@/lib/auth/session";
import { TEXTES_ENVOI, TEXTES_PANNES, TEXTES_REPONSE, annonceRetrait, messagePourCode } from "@/lib/messages";
import { cn } from "@/lib/utils";
import { lignesEtapes } from "@/lib/sessions/etapes";
import { estReprise, type EnvoiLocal } from "@/lib/sessions/envoi";
import { estRefus } from "@/lib/sessions/refus";

// Codes pour lesquels aucun message n'est affiché : l'écran dédié (connexion expirée) prend le relais, ou le
// compositeur porte déjà le message (`QUESTION_TROP_LONGUE`, prop `erreur` du compositeur ; `RATE_LIMITED` : bandeau avec
// décompte au-dessus du compositeur, story 5.3).
const CODES_SANS_MESSAGE = new Set(["CONNEXION_EXPIREE", "QUESTION_TROP_LONGUE", "RATE_LIMITED", "ANNULE"]);

/** Actions proposées sous la dernière question d'un envoi en panne ou interrompu (story 3.13). */
export interface ActionsPanne {
  /** « Renvoyer » : même `client_message_id`, même contenu. Absent : aucun bouton. */
  renvoyer?: () => void;
  /** « Régénérer » après un arrêt volontaire dont le flux était ouvert (cible résolue à l'action). */
  regenerer?: () => void;
  /**
   * « Reformuler » : refus de garde-fou (story 5.3, retire bulle et bandeau) ou Réponse retirée (story 5.8, replace la question dans
   * le compositeur sans rien retirer de l'historique).
   */
  reformuler?: () => void;
  /** Action en cours de préparation : le bouton est inactif (aria-disabled), jamais deux fois. */
  occupe?: boolean;
}

// Codes de panne sans « Renvoyer » : un écran dédié prend le relais, le refus relève de l'epic 5, ou la panne dure
// (`IA_CREDIT_EPUISE` : crédit du fournisseur épuisé, la question reste dans sa bulle et l'étudiant la renverra plus tard).
const CODES_SANS_RENVOI = new Set([
  "IA_CREDIT_EPUISE",
  "CONNEXION_EXPIREE",
  "COMPTE_DESACTIVE",
  "SESSION_SUPPRIMEE",
  "REFUS_GARDE_FOU",
  "HORS_CADRE",
  "PII_CONFIRMATION_REQUISE",
  "RATE_LIMITED",
]);

/** « Renvoyer » : action principale (button-primary, 44 px, un seul par zone), utilisable au clavier. */
export function BoutonRenvoyer({ surClic, occupe = false }: { surClic: () => void; occupe?: boolean }) {
  const enLigne = useEnLigne();
  const inactif = occupe || !enLigne; // hors ligne : désactivé, avec son message
  return (
    <div className="flex flex-col items-start gap-1">
      <button
        type="button"
        aria-disabled={inactif || undefined}
        aria-describedby={enLigne ? undefined : "renvoyer-hors-ligne"}
        onClick={() => {
          if (!inactif) surClic();
        }}
        className={buttonVariants({ variant: "primary" })}
      >
        {TEXTES_PANNES.renvoyer}
      </button>
      {!enLigne && (
        <p id="renvoyer-hors-ligne" className="meta text-ink-muted">
          {TEXTES_PANNES.renvoyerHorsLigne}
        </p>
      )}
    </div>
  );
}

/** Avertissement d'une panne : icône d'avertissement, jamais de rouge ; « Renvoyer » est ajouté par `ZonePanne` (story 3.13). */
export function MessageErreurEnvoi({ code }: { code: string }) {
  if (CODES_SANS_MESSAGE.has(code)) return null;
  return (
    <p role="alert" className="body flex items-start gap-2 text-ink">
      <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-warning" />
      <span className="sr-only">{TEXTES_ENVOI.avertissement} : </span>
      {messagePourCode(code)}
    </p>
  );
}

// Panne d'un envoi (story 3.13) : message du code avec icône d'avertissement, sans rouge, puis « Renvoyer » (ou « Se
// reconnecter » quand la connexion a expiré : brouillon et question conservés). Une coupure du flux après du texte
// reçu (`FLUX_INTERROMPU`) est une « Réponse interrompue » : texte conservé, mention et message dédiés.
function ZonePanne({ envoi, actions }: { envoi: EnvoiLocal; actions?: ActionsPanne }) {
  const code = envoi.codePanne;
  if (code === null) return null;
  // Refus de garde-fou : bandeau dédié (région d'état permanente de `CorpsReponse`), ni message d'alerte ni « Renvoyer ».
  if (estRefus(code)) return null;
  if (code === "CONNEXION_EXPIREE") {
    return (
      <div className="flex flex-col gap-3">
        <p role="alert" className="body flex items-start gap-2 text-ink">
          <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-warning" />
          <span className="sr-only">{TEXTES_ENVOI.avertissement} : </span>
          {messagePourCode(code)}
        </p>
        <button
          type="button"
          className={cn(buttonVariants({ variant: "primary" }), "self-start")}
          onClick={() => void signalerConnexionExpiree()}
        >
          {TEXTES_PANNES.reconnecter}
        </button>
      </div>
    );
  }
  const coupure = code === "FLUX_INTERROMPU" && envoi.texte !== "";
  return (
    <div className="flex flex-col gap-3">
      {coupure ? (
        <>
          <p className="label text-ink-muted">{TEXTES_PANNES.reponseInterrompue}</p>
          <p role="alert" className="body flex items-start gap-2 text-ink">
            <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-warning" />
            <span className="sr-only">{TEXTES_ENVOI.avertissement} : </span>
            {TEXTES_PANNES.reponseInterrompueDetail}
          </p>
        </>
      ) : (
        <MessageErreurEnvoi code={code} />
      )}
      {actions?.renvoyer && !CODES_SANS_RENVOI.has(code) && (
        <BoutonRenvoyer surClic={actions.renvoyer} occupe={actions.occupe} />
      )}
    </div>
  );
}

// Arrêt volontaire (story 3.13) : le texte reçu reste affiché, la mention « Génération interrompue. » et « Régénérer »
// (le flux était ouvert, la Réponse existe côté serveur) ou « Renvoyer » (rien n'avait encore été accepté).
function ZoneInterruption({ envoi, actions }: { envoi: EnvoiLocal; actions?: ActionsPanne }) {
  return (
    <div className="flex flex-col gap-3">
      <p className="body text-ink-muted">{TEXTES_PANNES.generationInterrompue}</p>
      {envoi.ouvert === true
        ? actions?.regenerer && (
            <button
              type="button"
              aria-disabled={actions.occupe || undefined}
              className={cn(buttonVariants({ variant: "secondary" }), "self-start")}
              onClick={() => {
                if (!actions.occupe) actions.regenerer?.();
              }}
            >
              {TEXTES_PANNES.regenerer}
            </button>
          )
        : actions?.renvoyer && <BoutonRenvoyer surClic={actions.renvoyer} occupe={actions.occupe} />}
    </div>
  );
}

// Région d'état PERMANENTE (déjà dans le DOM) dont on change le texte : « Recherche en cours » est annoncé une
// seule fois, à l'entrée en attente. Le texte n'apparaît qu'après le montage, pour être annoncé comme un changement.
export function AnnonceRecherche({ actif }: { actif: boolean }) {
  const [prete, setPrete] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setPrete(true), 50);
    return () => clearTimeout(t);
  }, []);
  return (
    <p role="status" className="sr-only">
      {prete && actif ? TEXTES_ENVOI.rechercheEnCours : ""}
    </p>
  );
}

// Trois points d'attente (fixes sous `prefers-reduced-motion`), masqués aux lecteurs d'écran.
export function IndicateurAttente() {
  return (
    <span className="inline-flex items-center gap-1 py-2">
      {[0, 1, 2].map((i) => (
        <span
          key={i}
          aria-hidden="true"
          data-testid="point-attente"
          style={{ animationDelay: `${i * 200}ms` }}
          className="point-attente size-2 rounded-full bg-ink-muted"
        />
      ))}
    </span>
  );
}

/** Aveu d'une réponse sans source fiable (en direct ou rechargée) : texte fixe de `lib/messages/`, ni puce de source ni citation. */
export function MessageAveu({ actions = null, noteId }: { actions?: ReactNode; noteId?: string }) {
  return (
    <Message role="reponse" decritPar={noteId}>
      {messagePourCode("AUCUNE_SOURCE_FIABLE")}
      {actions}
    </Message>
  );
}

/** Aucun contenu encore arrivé : points d'attente affichés. */
export function estEnAttente(envoi: EnvoiLocal): boolean {
  return envoi.phase === "en_cours" && envoi.texte === "" && !envoi.retiree;
}

/** Note `info` sous la Réponse (sujet sensible) : icône, fond `surface`, jamais un bandeau. */
export function NoteInformation({ children, id }: { children: string; id?: string }) {
  return (
    <aside
      id={id}
      aria-label={TEXTES_ENVOI.noteInformation}
      className="body flex items-start gap-2 self-start rounded-lg bg-surface px-4 py-2 text-ink"
    >
      <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0 [stroke-width:1.75]" />
      {children}
    </aside>
  );
}

// Annonce de fin de génération : paragraphe permanent (déjà dans le DOM) dont le texte change UNE fois, quand
// la génération se termine. Les fragments ne sont jamais annoncés (messages en `aria-live="off"`).
//  - `statut` et `issue` « ok » : « La réponse est prête. » ;
//  - sans source fiable : la mention fixe elle-même (rien d'autre) ;
//  - retrait : « Réponse retirée. » suivi du texte du bandeau, dès l'événement `retrait` (une seule fois : le texte ne change plus
//    à `fin`) ; une panne est annoncée par son propre `role="alert"`.
// Un envoi déjà terminé au montage (retour sur la page) n'est pas annoncé.
export function texteAnnonceFin(envoi: EnvoiLocal): string {
  if (envoi.codePanne !== null) return "";
  if (envoi.retiree) return annonceRetrait(envoi.motifRetrait);
  if (envoi.phase !== "termine" || envoi.fin === null) return "";
  if (envoi.fin.issue === "AUCUNE_SOURCE_FIABLE") return messagePourCode("AUCUNE_SOURCE_FIABLE");
  if (envoi.fin.statut === "ok" && envoi.fin.issue === "ok") return TEXTES_REPONSE.reponsePrete;
  return "";
}

export function AnnonceFinReponse({ envoi }: { envoi: EnvoiLocal }) {
  const [vuEnCours, setVuEnCours] = useState(envoi.phase === "en_cours");
  if (envoi.phase === "en_cours" && !vuEnCours) setVuEnCours(true);
  return <p className="sr-only">{vuEnCours ? texteAnnonceFin(envoi) : ""}</p>;
}

// Réponse d'un envoi (sans la question) : points d'attente tant qu'aucun contenu n'est arrivé, Réponse en Markdown
// assaini avec curseur pendant la génération, mention fixe sans source fiable, note de sujet sensible, avertissement
// de panne. Fin : plus aucun indicateur, annonce unique. `actions` : rangée d'actions (story 3.12), déjà nulle en génération.
function CorpsReponse({ envoi, actions, panne }: { envoi: EnvoiLocal; actions: ReactNode; panne?: ActionsPanne }) {
  const attente = estEnAttente(envoi);
  const aucuneSource = envoi.fin?.issue === "AUCUNE_SOURCE_FIABLE";
  const avecEtapes = lignesEtapes(envoi.etapes).length > 0;
  // Réponse de conversation (story 9.1) : du texte sans autre étape que l'analyse, donc aucune étape de recherche à déplier.
  const sansRecherche = envoi.texte !== "" && envoi.etapes.every((e) => e.etape === "analyse");
  // Sources : avant `sources` (génération) les marqueurs bruts sont masqués (`null`) ; une fois la Réponse
  // terminée sans `sources` (ou en panne, ou sans source fiable), tout marqueur est retiré (`[]`).
  const termine = envoi.phase === "termine";
  const fiable = envoi.fin !== null && envoi.codePanne === null && !aucuneSource;
  const sources = termine ? (fiable ? (envoi.sources ?? []) : []) : envoi.sources;
  // Décision `web` (story 3.11) : phrase fixe avant le texte, dès l'étape de génération (`decision`) ou à la fin.
  // Même règle qu'en historique : `fin` ok reçue, décision web, issue ok (jamais sur l'étape seule, ni après coupure ou erreur).
  const finOk = envoi.fin !== null && envoi.fin.statut === "ok" && envoi.codePanne === null && !envoi.retiree;
  const decisionWeb = finOk && envoi.fin?.decision === "web" && envoi.fin.issue === "ok";
  // Sujet sensible (story 5.5) : la note est rattachée à la Réponse (aria-describedby de son article).
  const sensible = envoi.fin?.sujetSensible === true && envoi.fin.statut === "ok" && !envoi.retiree;
  const noteId = sensible ? `note-sensible-${envoi.clientMessageId}` : undefined;
  return (
    <>
      {/* Étapes de recherche : lignes pendant l'attente (la dernière pulse), puis une ligne dépliable. */}
      {!sansRecherche && <EtapesRecherche etapes={envoi.etapes} enAttente={attente} />}
      {attente && !avecEtapes && (
        <Message role="reponse">
          <IndicateurAttente />
        </Message>
      )}
      {envoi.retiree ? (
        // Réponse retirée (story 5.8) : le bandeau remplace sur place le texte déjà reçu (même `Message`, même emplacement) ;
        // ni sources, ni citations, ni actions de Réponse, ni note de sujet sensible, ni note web.
        <Message role="reponse">
          <BannerGuardrail
            variante="retrait"
            motif={envoi.motifRetrait}
            surReformuler={panne?.reformuler}
            renvoyer={panne?.renvoyer ? <BoutonRenvoyer surClic={panne.renvoyer} occupe={panne.occupe} /> : undefined}
          />
        </Message>
      ) : (
        <>
          {envoi.texte !== "" && (
            <Reponse
              // Après une reprise, composant neuf : le rendu regroupé ne garde jamais le texte refusé.
              key={estReprise(envoi) ? "reprise" : "initiale"}
              texte={envoi.texte}
              enGeneration={envoi.phase === "en_cours"}
              aboutie={finOk}
              animee
              cle={envoi.clientMessageId}
              sources={sources}
              ouvertureWeb={decisionWeb}
              webNonConsulte={finOk && envoi.fin?.webNonConsulte === true && !aucuneSource}
              actions={actions}
              noteId={noteId}
            />
          )}
          {aucuneSource && <MessageAveu actions={actions} noteId={noteId} />}
          {sensible && <NoteInformation id={noteId}>{TEXTES_ENVOI.sujetSensible}</NoteInformation>}
        </>
      )}
      {envoi.interrompue === true && envoi.codePanne === null && <ZoneInterruption envoi={envoi} actions={panne} />}
      <ZonePanne envoi={envoi} actions={panne} />
      {/* Refus de garde-fou (story 5.3) : région d'état présente dès la bulle de la question (vide), le bandeau y apparaît
          et est annoncé ; aucune étape ni attente. État d'écran seulement : jamais écrit, jamais rechargé. */}
      <div role="status">
        {estRefus(envoi.codePanne) && (
          <BannerGuardrail variante="refus" code={envoi.codePanne ?? undefined} surReformuler={panne?.reformuler} />
        )}
      </div>
      <AnnonceFinReponse envoi={envoi} />
    </>
  );
}

// Question et Réponse d'un envoi : bulle de question immédiate, puis la Réponse (`CorpsReponse`).
// Régénération (story 3.12, `remplaceMessageId`) : aucune question ; la nouvelle Réponse s'écrit à la place de
// l'ancienne (masquée par la vue dès le premier contenu) ; en échec, seul le message d'erreur s'affiche et la
// Réponse remplacée reste visible. `reponseMasquee` : une régénération a remplacé cette Réponse, seule la question reste.
export function EnvoiEnDirect({
  envoi,
  actions = null,
  reponseMasquee = false,
  panne,
}: {
  envoi: EnvoiLocal;
  actions?: ReactNode;
  reponseMasquee?: boolean;
  /** « Renvoyer », « Régénérer » : seulement sous le dernier envoi (le parent décide). */
  panne?: ActionsPanne;
}) {
  if (envoi.remplaceMessageId) {
    if (reponseMasquee) return null; // remplacée à son tour par une régénération plus récente
    // Régénération arrêtée : l'ancienne Réponse reste affichée, le texte partiel n'est montré qu'après relecture de la conversation.
    if (envoi.interrompue === true && envoi.codePanne === null) return <ZoneInterruption envoi={envoi} actions={panne} />;
    if (envoi.codePanne === null) return <CorpsReponse envoi={envoi} actions={actions} panne={panne} />;
    return (
      <>
        <MessageErreurEnvoi code={envoi.codePanne} />
        <AnnonceFinReponse envoi={envoi} />
      </>
    );
  }
  return (
    <>
      <Message role="question">{envoi.question}</Message>
      {!reponseMasquee && <CorpsReponse envoi={envoi} actions={actions} panne={panne} />}
    </>
  );
}
