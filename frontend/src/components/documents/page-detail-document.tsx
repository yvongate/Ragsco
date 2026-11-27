"use client";

import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ErreurApi } from "@/lib/api/client";
import { relancerIndexation, type DocumentDetail } from "@/lib/documents/api";
import { deposerToastDiffere } from "@/lib/documents/toast-differe";
import { etiquetteFormat, formaterDate, formaterDateHeure, formaterTaille } from "@/lib/documents/format";
import {
  MESSAGES_SUPPRESSION,
  TEXTES_DETAIL,
  TEXTES_DOCUMENTS,
  TEXTES_SUPPRESSION,
  messagePourCode,
  messagePourDetail,
  messagePourEchec,
} from "@/lib/messages";
import { cn } from "@/lib/utils";
import { ActionSupprimer } from "./action-supprimer";
import { BadgeStatut } from "./badge-statut";
import { DialogueConfirmation } from "./dialogue-confirmation";
import { FormulaireModification } from "./formulaire-modification";
import { PassagesQuarantaine } from "./passages-quarantaine";
import { PastilleContenuSuspect } from "./pastille-contenu-suspect";
import { ProgressionIndexation } from "./progression-indexation";
import { Toast } from "./toast";
import { useDetailDocument } from "./use-detail-document";

const LIEN =
  "inline-flex min-h-touch items-center gap-2 text-accent-ink underline underline-offset-2 outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring";

function Squelette({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cn("pulse-lent rounded-md bg-border", className)} />;
}

function SqueletteDetail() {
  return (
    <div role="status" aria-label={TEXTES_DETAIL.chargement} className="flex flex-col gap-3">
      {[0, 1, 2, 3, 4].map((i) => (
        <Squelette key={i} className="h-10 w-full" />
      ))}
    </div>
  );
}

function Information({ libelle, children }: { libelle: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-1">
      <dt className="meta text-ink-muted">{libelle}</dt>
      <dd className="body min-w-0 break-words text-ink">{children}</dd>
    </div>
  );
}

// Détail d'un Document (`/admin/documents/<id>`) : informations, « Modifier », « Réindexer » et
// passages en quarantaine, et « Supprimer » (story 2.8, quel que soit le statut ; après la suppression,
// retour à la liste où le toast « Document supprimé » est annoncé). Page à une colonne de 400 px au plus,
// lisible dès 320 px.
export function PageDetailDocument({ id }: { id: string }) {
  const routeur = useRouter();
  const [file, setFile] = useState<{ message: string; id: number }[]>([]);
  const compteur = useRef(0);
  const [annonces, setAnnonces] = useState<{ id: number; texte: string }[]>([]);
  const empiler = useCallback((message: string) => {
    compteur.current += 1;
    const numero = compteur.current;
    setFile((f) => [...f, { message, id: numero }]);
  }, []);
  const surTermine = useCallback(
    (fiche: DocumentDetail) => {
      empiler(TEXTES_DOCUMENTS.indexe(fiche.nom));
      compteur.current += 1;
      const numero = compteur.current;
      setAnnonces((a) => [...a, { id: numero, texte: TEXTES_DOCUMENTS.annonceIndexe(fiche.nom) }]);
    },
    [empiler],
  );
  useEffect(() => {
    if (annonces.length === 0) return;
    const minuteur = setTimeout(() => setAnnonces([]), 6_000);
    return () => clearTimeout(minuteur);
  }, [annonces]);

  const detail = useDetailDocument(id, { surTermine });
  const { etat, document: fiche, recharger, remplacer } = detail;

  const titre = useRef<HTMLHeadingElement>(null);
  const declencheurModifier = useRef<HTMLButtonElement>(null);
  const retourModifier = useRef(false);
  const declencheurReindexer = useRef<HTMLButtonElement>(null);
  const [edition, setEdition] = useState(false);
  const [dialogueReindexer, setDialogueReindexer] = useState(false);
  const [reindexOccupe, setReindexOccupe] = useState(false);
  const [erreurDialogue, setErreurDialogue] = useState<string | null>(null);
  const [erreurReindex, setErreurReindex] = useState<string | null>(null);
  // Message d'un passage obsolète : emplacement de la page, il survit à la section démontée.
  const [refusPassage, setRefusPassage] = useState<string | null>(null);
  const regionRefus = useRef<HTMLParagraphElement>(null);
  const verrouReindex = useRef(false);
  const idAide = useId();

  const quarantaine = fiche !== null && (fiche.contenu_suspect || fiche.nb_passages_en_quarantaine > 0);

  // Focus rendu au bouton « Modifier » à la fermeture du formulaire.
  useEffect(() => {
    if (!edition && retourModifier.current) {
      retourModifier.current = false;
      declencheurModifier.current?.focus();
    }
  }, [edition]);

  // Arrivée par la pastille de la liste (`#quarantaine`) : la section est montrée et reçoit le focus.
  const defile = useRef(false);
  useEffect(() => {
    if (defile.current || !quarantaine || window.location.hash !== "#quarantaine") return;
    defile.current = true;
    const section = window.document.getElementById("quarantaine");
    section?.scrollIntoView?.();
    window.document.getElementById("quarantaine-titre")?.focus();
  }, [quarantaine]);

  const focaliserApresDecision = (suite: DocumentDetail) => {
    setTimeout(() => {
      const cible =
        suite.contenu_suspect || suite.nb_passages_en_quarantaine > 0
          ? window.document.getElementById("quarantaine-titre")
          : titre.current;
      cible?.focus();
    }, 0);
  };

  const surDecisionPassage = useCallback(
    (suite: DocumentDetail, decision: "autoriser" | "retirer") => {
      setRefusPassage(null);
      remplacer(suite);
      empiler(decision === "autoriser" ? TEXTES_DETAIL.passageAutorise : TEXTES_DETAIL.passageRetire);
      focaliserApresDecision(suite);
    },
    [remplacer, empiler],
  );

  const surRefusPassage = useCallback((message: string) => {
    setRefusPassage(message);
    // Le passage décidé a pu disparaître avec son déclencheur : le focus va au message, élément stable.
    setTimeout(() => regionRefus.current?.focus(), 0);
  }, []);

  const surSupprime = useCallback(
    ({ introuvable }: { introuvable: boolean }) => {
      deposerToastDiffere(introuvable ? MESSAGES_SUPPRESSION.DOCUMENT_INTROUVABLE : TEXTES_SUPPRESSION.supprime);
      routeur.push("/admin/documents");
    },
    [routeur],
  );

  const reindexer = async () => {
    if (!fiche || verrouReindex.current) return;
    verrouReindex.current = true;
    setReindexOccupe(true);
    setErreurDialogue(null);
    try {
      const reponse = await relancerIndexation(fiche.id);
      remplacer({ ...fiche, ...reponse });
      setDialogueReindexer(false);
      setErreurReindex(null);
      empiler(TEXTES_DETAIL.reindexationLancee);
      setTimeout(() => titre.current?.focus(), 0);
    } catch (e) {
      const code = e instanceof ErreurApi ? e.code : "ERREUR_INCONNUE";
      if (code === "INDEXATION_NON_RELANCABLE" || code === "DOCUMENT_INTROUVABLE") {
        setDialogueReindexer(false);
        setErreurReindex(messagePourDetail(code));
        void recharger();
      } else {
        setErreurDialogue(messagePourDetail(code));
      }
    } finally {
      verrouReindex.current = false;
      setReindexOccupe(false);
    }
  };

  const retour = (
    <Link href="/admin/documents" className={LIEN}>
      <ArrowLeft aria-hidden="true" className="size-4 shrink-0 [stroke-width:1.75]" />
      {TEXTES_DETAIL.retourListe}
    </Link>
  );

  if (etat === "chargement") {
    return (
      <div className="flex w-full max-w-[400px] min-w-0 flex-col gap-6">
        {retour}
        <SqueletteDetail />
      </div>
    );
  }

  if (etat === "introuvable" || (etat === "ok" && fiche === null)) {
    return (
      <div className="flex w-full max-w-[400px] min-w-0 flex-col gap-4">
        <h1 className="display text-ink">{TEXTES_DETAIL.titre}</h1>
        <p role="alert" className="body text-ink">
          {TEXTES_DETAIL.introuvable}
        </p>
        <div>{retour}</div>
      </div>
    );
  }

  if (etat === "erreur" || fiche === null) {
    return (
      <div className="flex w-full max-w-[400px] min-w-0 flex-col gap-4">
        <h1 className="display text-ink">{TEXTES_DETAIL.titre}</h1>
        <div className="flex flex-wrap items-center gap-3">
          <p role="alert" className="body text-ink">
            {messagePourCode(detail.codeErreur)}
          </p>
          <Button variant="secondary" onClick={detail.reessayer}>
            {TEXTES_DOCUMENTS.reessayer}
          </Button>
        </div>
        <div>{retour}</div>
      </div>
    );
  }

  const actif = fiche.statut === "en_attente" || fiche.statut === "en_cours";
  const libelleReindexer = fiche.statut === "echec" ? TEXTES_DOCUMENTS.relancer : TEXTES_DETAIL.reindexer;

  return (
    <div className="flex w-full max-w-[400px] min-w-0 flex-col gap-6">
      {retour}

      <div className="flex flex-col items-start gap-3">
        <h1 id="titre-detail" ref={titre} tabIndex={-1} className="display min-w-0 break-words text-ink outline-none">
          {fiche.nom}
        </h1>
        {fiche.contenu_suspect && <PastilleContenuSuspect href="#quarantaine" />}
      </div>

      <div aria-live="polite" className="sr-only">
        {annonces.map((a) => (
          <p key={a.id}>{a.texte}</p>
        ))}
      </div>

      {detail.actualisationEchouee && (
        <p role="status" className="body rounded-md border border-border bg-surface px-4 py-3 text-ink">
          {TEXTES_DETAIL.actualisationEchouee}
        </p>
      )}

      <div className="flex flex-col gap-2">
        <div className="flex flex-wrap gap-3">
          {!edition && (
            <Button
              ref={declencheurModifier}
              variant="secondary"
              onClick={() => setEdition(true)}
            >
              {TEXTES_DETAIL.modifier}
            </Button>
          )}
          <Button
            ref={declencheurReindexer}
            variant="secondary"
            disabled={actif}
            aria-describedby={actif ? idAide : undefined}
            onClick={() => {
              setErreurDialogue(null);
              setErreurReindex(null);
              setDialogueReindexer(true);
            }}
          >
            {libelleReindexer}
          </Button>
          <ActionSupprimer
            id={fiche.id}
            nom={fiche.nom}
            surSupprime={surSupprime}
            surDemande={detail.suspendre}
          />
        </div>
        {actif && (
          <p id={idAide} className="meta text-ink-muted">
            {TEXTES_DETAIL.reindexerDejaEnCours}
          </p>
        )}
        {erreurReindex && (
          <p role="alert" className="body text-ink">
            {erreurReindex}
          </p>
        )}
        {refusPassage && (
          <p ref={regionRefus} tabIndex={-1} role="alert" className="body text-ink outline-none">
            {refusPassage}
          </p>
        )}
      </div>

      {edition ? (
        <FormulaireModification
          document={fiche}
          surEnregistre={(suite) => {
            remplacer(suite);
            empiler(TEXTES_DETAIL.modificationsEnregistrees);
            retourModifier.current = true;
            setEdition(false);
          }}
          surMatiereRenommee={() => {
            empiler(TEXTES_DETAIL.matiereRenommee);
            void recharger();
          }}
          surFermer={() => {
            retourModifier.current = true;
            setEdition(false);
          }}
          surIntrouvable={() => void recharger()}
        />
      ) : (
        <section aria-labelledby="informations-titre" className="flex flex-col gap-3">
          <h2 id="informations-titre" className="title text-ink">
            {TEXTES_DETAIL.informations}
          </h2>
          <dl className="flex flex-col gap-3">
            <Information libelle={TEXTES_DETAIL.champs.statut}>
              <div className="flex flex-col items-start gap-1">
                <BadgeStatut statut={fiche.statut} />
                {fiche.statut === "en_cours" && (
                  <ProgressionIndexation nom={fiche.nom} progression={fiche.progression} />
                )}
              </div>
            </Information>
            {fiche.statut === "echec" && (
              <Information libelle={TEXTES_DETAIL.champs.erreur}>{messagePourEchec(fiche.code_erreur)}</Information>
            )}
            <Information libelle={TEXTES_DETAIL.champs.format}>{etiquetteFormat(fiche.format)}</Information>
            <Information libelle={TEXTES_DETAIL.champs.taille}>{formaterTaille(fiche.taille_octets)}</Information>
            <Information libelle={TEXTES_DETAIL.champs.pages}>
              {fiche.nb_pages ?? TEXTES_DETAIL.pagesInconnues}
            </Information>
            <Information libelle={TEXTES_DETAIL.champs.matiere}>{fiche.matiere}</Information>
            <Information libelle={TEXTES_DETAIL.champs.categorie}>
              {TEXTES_DOCUMENTS.categories[fiche.categorie]}
            </Information>
            <Information libelle={TEXTES_DETAIL.champs.description}>
              <span className="whitespace-pre-wrap">{fiche.description ?? TEXTES_DETAIL.aucuneDescription}</span>
            </Information>
            <Information libelle={TEXTES_DETAIL.champs.importeLe}>{formaterDate(fiche.importe_le)}</Information>
            <Information libelle={TEXTES_DETAIL.champs.derniereIndexation}>
              {fiche.fin_le ? formaterDateHeure(fiche.fin_le) : TEXTES_DETAIL.aucuneIndexation}
            </Information>
          </dl>
        </section>
      )}

      {quarantaine && (
        <PassagesQuarantaine
          documentId={fiche.id}
          statut={fiche.statut}
          surDecision={surDecisionPassage}
          surActualise={() => void recharger()}
          surRefus={surRefusPassage}
          surIntrouvable={() => void recharger()}
        />
      )}

      {dialogueReindexer && (
        <DialogueConfirmation
          titre={fiche.statut === "echec" ? TEXTES_DETAIL.dialogueRelancerTitre : TEXTES_DETAIL.dialogueReindexerTitre}
          texte={TEXTES_DETAIL.dialogueReindexerTexte}
          libelleAction={fiche.statut === "echec" ? TEXTES_DOCUMENTS.relancer : TEXTES_DETAIL.reindexer}
          occupe={reindexOccupe}
          erreur={erreurDialogue}
          declencheur={declencheurReindexer}
          surConfirmer={() => void reindexer()}
          surAnnuler={() => setDialogueReindexer(false)}
        />
      )}

      <Toast
        message={file[0]?.message ?? null}
        identifiant={file[0]?.id ?? 0}
        surFin={() => setFile((f) => f.slice(1))}
      />
    </div>
  );
}
