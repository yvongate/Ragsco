"use client";

import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { Button } from "@/components/ui/button";
import { ErreurApi } from "@/lib/api/client";
import {
  autoriserPassage,
  listerPassagesQuarantaine,
  retirerPassage,
  type DocumentDetail,
  type PassageQuarantaine,
} from "@/lib/documents/api";
import { TEXTES_DETAIL, TEXTES_DOCUMENTS, messagePourCode, messagePourDetail } from "@/lib/messages";
import { DialogueConfirmation } from "./dialogue-confirmation";

type Decision = "autoriser" | "retirer";

// Section « Passages en quarantaine » : liste de la tentative courante, deux décisions par passage
// (chacune confirmée par un dialogue dont le focus initial est « Annuler »). Un passage obsolète
// (réindexation terminée entre-temps, déjà traité) actualise la liste et la fiche.
export function PassagesQuarantaine({
  documentId,
  statut,
  surDecision,
  surActualise,
  surRefus,
  surIntrouvable,
}: {
  documentId: string;
  /** Un changement de statut du Document (fin d'une réindexation) recharge la liste. */
  statut: DocumentDetail["statut"];
  surDecision: (fiche: DocumentDetail, decision: Decision) => void;
  /** La liste a été rechargée à cause d'un refus : la fiche doit l'être aussi. */
  surActualise: () => void;
  /** Message d'un passage obsolète : affiché par la page (emplacement qui survit à la section). */
  surRefus: (message: string) => void;
  surIntrouvable: () => void;
}) {
  const [etat, setEtat] = useState<"chargement" | "ok" | "erreur">("chargement");
  const [items, setItems] = useState<PassageQuarantaine[]>([]);
  const [codeListe, setCodeListe] = useState("ERREUR_INCONNUE");
  const [dialogue, setDialogue] = useState<{ decision: Decision; passage: PassageQuarantaine } | null>(null);
  const [erreurDialogue, setErreurDialogue] = useState<string | null>(null);
  const [occupe, setOccupe] = useState(false);
  const declencheur = useRef<HTMLElement | null>(null);
  const verrou = useRef(false);
  const numero = useRef(0);
  // Les rappels du parent changent à chaque rendu : ils passent par une référence pour ne pas relancer le chargement.
  const introuvable = useRef(surIntrouvable);
  useEffect(() => {
    introuvable.current = surIntrouvable;
  });

  // Lecture de la liste : seuls des `setState` après `await` (jamais de mise à jour synchrone).
  const lire = useCallback(async () => {
    const mien = ++numero.current;
    try {
      const reponse = await listerPassagesQuarantaine(documentId);
      if (mien !== numero.current) return;
      setItems(reponse.items);
      setEtat("ok");
    } catch (e) {
      if (mien !== numero.current) return;
      if (e instanceof ErreurApi && e.code === "DOCUMENT_INTROUVABLE") {
        introuvable.current();
        return;
      }
      setCodeListe(e instanceof ErreurApi ? e.code : "ERREUR_INCONNUE");
      setEtat("erreur");
    }
  }, [documentId]);

  const recharger = useCallback(
    (avecChargement: boolean) => {
      if (avecChargement) setEtat("chargement");
      return lire();
    },
    [lire],
  );

  // Chargement à l'ouverture (l'état initial est « chargement ») et à chaque changement de statut
  // (fin d'une réindexation), sans repasser par l'état de chargement.
  useEffect(() => {
    let annule = false;
    const mien = ++numero.current;
    listerPassagesQuarantaine(documentId).then(
      (reponse) => {
        if (annule || mien !== numero.current) return;
        setItems(reponse.items);
        setEtat("ok");
      },
      (e: unknown) => {
        if (annule || mien !== numero.current) return;
        if (e instanceof ErreurApi && e.code === "DOCUMENT_INTROUVABLE") return introuvable.current();
        setCodeListe(e instanceof ErreurApi ? e.code : "ERREUR_INCONNUE");
        setEtat("erreur");
      },
    );
    return () => {
      annule = true;
    };
  }, [documentId, statut]);

  const ouvrir = (decision: Decision, passage: PassageQuarantaine, bouton: HTMLElement) => {
    declencheur.current = bouton;
    setErreurDialogue(null);
    setDialogue({ decision, passage });
  };

  const confirmer = async () => {
    if (!dialogue || verrou.current) return;
    verrou.current = true;
    setOccupe(true);
    setErreurDialogue(null);
    const { decision, passage } = dialogue;
    numero.current++; // une lecture de liste en vol ne doit pas refaire apparaître un passage décidé
    try {
      const fiche = await (decision === "autoriser" ? autoriserPassage : retirerPassage)(documentId, passage.id);
      numero.current++;
      setItems((liste) => liste.filter((p) => p.id !== passage.id));
      setDialogue(null);
      surDecision(fiche, decision);
    } catch (e) {
      const code = e instanceof ErreurApi ? e.code : "ERREUR_INCONNUE";
      if (code === "PASSAGE_OBSOLETE" || code === "PASSAGE_INTROUVABLE") {
        setDialogue(null);
        surRefus(messagePourDetail(code));
        void recharger(false);
        surActualise();
      } else if (code === "DOCUMENT_INTROUVABLE") {
        setDialogue(null);
        surIntrouvable();
      } else {
        setErreurDialogue(messagePourDetail(code));
      }
    } finally {
      verrou.current = false;
      setOccupe(false);
    }
  };

  return (
    <section id="quarantaine" aria-labelledby="quarantaine-titre" className="flex flex-col gap-4 scroll-mt-4">
      <h2 id="quarantaine-titre" tabIndex={-1} className="title text-ink outline-none">
        {TEXTES_DETAIL.quarantaineTitre}
      </h2>
      <p className="body text-ink">{TEXTES_DETAIL.quarantaineExplication}</p>

      {etat === "chargement" && (
        <p role="status" className="body text-ink-muted">
          {TEXTES_DETAIL.quarantaineChargement}
        </p>
      )}
      {etat === "erreur" && (
        <div className="flex flex-wrap items-center gap-3">
          <p role="alert" className="body text-ink">
            {messagePourCode(codeListe)}
          </p>
          <Button variant="secondary" onClick={() => void recharger(true)}>
            {TEXTES_DOCUMENTS.reessayer}
          </Button>
        </div>
      )}
      {etat === "ok" && items.length === 0 && <p className="body text-ink-muted">{TEXTES_DETAIL.quarantaineVide}</p>}

      {etat === "ok" && items.length > 0 && (
        <ul className="flex flex-col gap-3">
          {items.map((p) => (
            <li key={p.id} data-testid="passage" className="flex flex-col gap-3 rounded-md border border-border bg-surface p-4">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span className="label text-ink">{TEXTES_DETAIL.page(p.page)}</span>
                {p.section && <span className="meta min-w-0 break-words text-ink-muted">{p.section}</span>}
                <span className="meta rounded-full bg-surface-raised px-2.5 py-1 text-ink">{TEXTES_DETAIL.nature[p.nature]}</span>
              </div>
              <p className="body whitespace-pre-wrap break-words text-ink">{p.texte}</p>
              {p.tronque && <p className="meta text-ink-muted">{TEXTES_DETAIL.tronque}</p>}
              <div className="flex flex-wrap gap-3">
                <Button
                  variant="secondary"
                  aria-label={TEXTES_DETAIL.autoriserPassage(TEXTES_DETAIL.nature[p.nature], p.page, p.section)}
                  onClick={(e) => ouvrir("autoriser", p, e.currentTarget)}
                >
                  {TEXTES_DETAIL.autoriser}
                </Button>
                <Button
                  variant="secondary"
                  aria-label={TEXTES_DETAIL.retirerPassage(TEXTES_DETAIL.nature[p.nature], p.page, p.section)}
                  onClick={(e) => ouvrir("retirer", p, e.currentTarget)}
                >
                  {TEXTES_DETAIL.retirer}
                </Button>
              </div>
            </li>
          ))}
        </ul>
      )}

      {dialogue && (
        <DialogueConfirmation
          titre={dialogue.decision === "autoriser" ? TEXTES_DETAIL.dialogueAutoriserTitre : TEXTES_DETAIL.dialogueRetirerTitre}
          texte={dialogue.decision === "autoriser" ? TEXTES_DETAIL.dialogueAutoriserTexte : TEXTES_DETAIL.dialogueRetirerTexte}
          libelleAction={
            dialogue.decision === "autoriser" ? TEXTES_DETAIL.dialogueAutoriserAction : TEXTES_DETAIL.dialogueRetirerAction
          }
          destructive={dialogue.decision === "retirer"}
          occupe={occupe}
          erreur={erreurDialogue}
          declencheur={declencheur as RefObject<HTMLElement | null>}
          surConfirmer={() => void confirmer()}
          surAnnuler={() => setDialogue(null)}
        />
      )}
    </section>
  );
}
