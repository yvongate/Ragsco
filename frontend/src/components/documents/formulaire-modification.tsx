"use client";

import { useEffect, useId, useRef, useState, type FormEvent, type RefObject } from "react";
import { CircleAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import { ErreurApi } from "@/lib/api/client";
import {
  LONGUEUR_MAX_DESCRIPTION,
  LONGUEUR_MAX_MATIERE,
  LONGUEUR_MAX_NOM,
  listerMatieres,
  modifierDocument,
  renommerMatiere,
  type DocumentDetail,
  type Matiere,
  type ModificationDocument,
} from "@/lib/documents/api";
import { TEXTES_DETAIL, TEXTES_DOCUMENTS, messagePourDetail } from "@/lib/messages";
import { cn } from "@/lib/utils";
import { DialogueConfirmation } from "./dialogue-confirmation";

const CREER = "__creer__";
const CATEGORIES = Object.keys(TEXTES_DOCUMENTS.categories) as (keyof typeof TEXTES_DOCUMENTS.categories)[];

const CHAMP =
  "input min-h-touch w-full rounded-md border border-border-strong bg-surface-raised px-3 py-2 text-ink outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring aria-[invalid=true]:border-danger";

function Erreur({ id, children }: { id: string; children: string }) {
  return (
    <p id={id} className="meta flex items-center gap-2 text-ink">
      <CircleAlert aria-hidden="true" className="size-4 shrink-0 text-danger" />
      {children}
    </p>
  );
}

// Formulaire de modification (nom, Matière existante ou créée, Catégorie, description) et renommage
// d'une Matière avec dialogue de confirmation. En cas d'échec, les valeurs saisies sont conservées et
// le message du code s'affiche. Aucun fichier ni réindexation n'est concerné.
export function FormulaireModification({
  document,
  surEnregistre,
  surMatiereRenommee,
  surFermer,
  surIntrouvable,
}: {
  document: DocumentDetail;
  surEnregistre: (fiche: DocumentDetail) => void;
  /** Le nom d'une Matière a changé : la fiche doit être relue. */
  surMatiereRenommee: (ancien: string, nouveau: string) => void;
  surFermer: () => void;
  surIntrouvable: () => void;
}) {
  const id = useId();
  const [nom, setNom] = useState(document.nom);
  // Renommages réussis pendant l'édition : la fiche parente peut ne pas être relue (échec réseau).
  const [renomme, setRenomme] = useState<Record<string, string>>({});
  const matiereDoc = renomme[document.matiere] ?? document.matiere;
  const [matiere, setMatiere] = useState(document.matiere);
  const [nouvelleMatiere, setNouvelleMatiere] = useState("");
  const [categorie, setCategorie] = useState<string>(document.categorie);
  const [description, setDescription] = useState(document.description ?? "");
  const [touches, setTouches] = useState<Record<string, boolean>>({});
  const [matieres, setMatieres] = useState<Matiere[]>([]);
  const [matieresEchec, setMatieresEchec] = useState(false);
  const [erreur, setErreur] = useState<string | null>(null);
  const [occupe, setOccupe] = useState(false);
  const verrou = useRef(false);
  const titre = useRef<HTMLHeadingElement>(null);
  const messageErreur = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    if (erreur) messageErreur.current?.focus();
  }, [erreur]);
  const selectMatiere = useRef<HTMLSelectElement>(null);

  // Renommage de Matière.
  const [renommage, setRenommage] = useState<string | null>(null); // nouveau nom saisi ; null = fermé
  const [dialogueRenommage, setDialogueRenommage] = useState(false);
  const [renommageOccupe, setRenommageOccupe] = useState(false);
  const [erreurRenommage, setErreurRenommage] = useState<string | null>(null);
  const declencheurRenommage = useRef<HTMLButtonElement>(null);
  const verrouRenommage = useRef(false);

  useEffect(() => {
    titre.current?.focus();
  }, []);

  useEffect(() => {
    const c = new AbortController();
    listerMatieres(c.signal).then(setMatieres, (e: unknown) => {
      if (!c.signal.aborted && !(e instanceof ErreurApi && e.code === "CONNEXION_EXPIREE")) setMatieresEchec(true);
    });
    return () => c.abort();
  }, []);

  const noms = Array.from(new Set([matiereDoc, ...matieres.map((m) => m.nom)]));
  const matiereChoisie = matiere !== CREER && matiere !== "" ? matieres.find((m) => m.nom === matiere) : undefined;
  const matiereFinale = (matiere === CREER ? nouvelleMatiere : matiere).trim();

  const nomFinal = nom.trim();
  const descriptionFinale = description.trim();
  const corps: ModificationDocument = {};
  if (nomFinal !== document.nom && nomFinal !== "") corps.nom = nomFinal;
  if (matiereFinale !== matiereDoc && matiereFinale !== "") corps.matiere = matiereFinale;
  if (categorie !== document.categorie && categorie !== "") corps.categorie = categorie as DocumentDetail["categorie"];
  if (descriptionFinale !== (document.description ?? "").trim()) corps.description = descriptionFinale || null;
  const valide = nomFinal !== "" && matiereFinale !== "" && categorie !== "";
  const modifie = Object.keys(corps).length > 0;

  const toucher = (champ: string) => setTouches((t) => ({ ...t, [champ]: true }));
  const erreurNom = touches.nom && nomFinal === "" ? TEXTES_DOCUMENTS.nomRequis : null;
  const erreurMatiere =
    touches.nouvelleMatiere && matiere === CREER && nouvelleMatiere.trim() === ""
      ? TEXTES_DOCUMENTS.nouvelleMatiereRequise
      : null;

  const enregistrer = async () => {
    if (verrou.current || !valide || !modifie) return;
    verrou.current = true;
    setOccupe(true);
    setErreur(null);
    try {
      const fiche = await modifierDocument(document.id, corps);
      surEnregistre(fiche);
    } catch (e) {
      const code = e instanceof ErreurApi ? e.code : "ERREUR_INCONNUE";
      setErreur(messagePourDetail(code));
      if (code === "DOCUMENT_INTROUVABLE") surIntrouvable();
    } finally {
      verrou.current = false;
      setOccupe(false);
    }
  };

  const surSoumission = (e: FormEvent) => {
    e.preventDefault();
    void enregistrer();
  };

  const ouvrirRenommage = () => {
    setRenommage(matiereChoisie?.nom ?? matiere);
    setErreurRenommage(null);
  };
  const fermerRenommage = () => {
    setRenommage(null);
    setDialogueRenommage(false);
    setErreurRenommage(null);
  };

  const nouveauNom = (renommage ?? "").trim();
  const renommagePossible = matiereChoisie !== undefined && nouveauNom !== "" && nouveauNom !== matiereChoisie.nom;

  const confirmerRenommage = async () => {
    if (verrouRenommage.current || !matiereChoisie || !renommagePossible) return;
    verrouRenommage.current = true;
    setRenommageOccupe(true);
    try {
      const mise = await renommerMatiere(matiereChoisie.id, nouveauNom);
      const ancien = matiereChoisie.nom;
      setMatieres((liste) => liste.map((m) => (m.id === mise.id ? { ...m, nom: mise.nom } : m)));
      setMatiere((courante) => (courante === ancien ? mise.nom : courante));
      if (matiereDoc === ancien) setRenomme((r) => ({ ...r, [document.matiere]: mise.nom }));
      fermerRenommage();
      surMatiereRenommee(ancien, mise.nom);
      setTimeout(() => selectMatiere.current?.focus(), 0);
    } catch (e) {
      const code = e instanceof ErreurApi ? e.code : "ERREUR_INCONNUE";
      setErreurRenommage(messagePourDetail(code));
      setDialogueRenommage(false);
      // Matière disparue ou liste périmée : la liste des matières est relue.
      if (code === "MATIERE_INTROUVABLE") listerMatieres().then(setMatieres, () => setMatieresEchec(true));
    } finally {
      verrouRenommage.current = false;
      setRenommageOccupe(false);
    }
  };

  return (
    <section aria-labelledby={`${id}-titre`} className="rounded-lg border border-border bg-surface-raised p-4">
      <h2 id={`${id}-titre`} ref={titre} tabIndex={-1} className="title mb-4 text-ink outline-none">
        {TEXTES_DETAIL.modificationTitre}
      </h2>
      <form onSubmit={surSoumission} noValidate className="flex flex-col gap-4">
        <fieldset disabled={occupe} className="flex min-w-0 flex-col gap-4">
          <div className="flex flex-col gap-1.5">
            <label htmlFor={`${id}-nom`} className="label text-ink">
              {TEXTES_DOCUMENTS.nom}
            </label>
            <input
              id={`${id}-nom`}
              type="text"
              value={nom}
              maxLength={LONGUEUR_MAX_NOM}
              required
              aria-required="true"
              aria-invalid={erreurNom ? true : undefined}
              aria-describedby={erreurNom ? `${id}-erreur-nom` : undefined}
              onChange={(e) => setNom(e.target.value)}
              onBlur={() => toucher("nom")}
              className={CHAMP}
            />
            {erreurNom && <Erreur id={`${id}-erreur-nom`}>{erreurNom}</Erreur>}
          </div>

          <div className="flex flex-col gap-1.5">
            <label htmlFor={`${id}-matiere`} className="label text-ink">
              {TEXTES_DOCUMENTS.matiere}
            </label>
            <select
              id={`${id}-matiere`}
              ref={selectMatiere}
              value={matiere}
              required
              aria-required="true"
              onChange={(e) => {
                setMatiere(e.target.value);
                fermerRenommage();
              }}
              className={CHAMP}
            >
              {noms.map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
              <option value={CREER}>{TEXTES_DOCUMENTS.creerMatiere}</option>
            </select>
            {matiere === CREER && (
              <>
                <label htmlFor={`${id}-nouvelle-matiere`} className="label text-ink">
                  {TEXTES_DOCUMENTS.nouvelleMatiere}
                </label>
                <input
                  id={`${id}-nouvelle-matiere`}
                  type="text"
                  value={nouvelleMatiere}
                  maxLength={LONGUEUR_MAX_MATIERE}
                  required
                  aria-required="true"
                  aria-invalid={erreurMatiere ? true : undefined}
                  aria-describedby={erreurMatiere ? `${id}-erreur-matiere` : undefined}
                  onChange={(e) => setNouvelleMatiere(e.target.value)}
                  onBlur={() => toucher("nouvelleMatiere")}
                  className={CHAMP}
                />
                {erreurMatiere && <Erreur id={`${id}-erreur-matiere`}>{erreurMatiere}</Erreur>}
              </>
            )}
            {matieresEchec && <p className="meta text-ink-muted">{TEXTES_DOCUMENTS.matieresIndisponibles}</p>}

            {matiereChoisie && renommage === null && (
              <div>
                <Button ref={declencheurRenommage} type="button" variant="ghost" onClick={ouvrirRenommage}>
                  {TEXTES_DETAIL.renommerMatiere}
                </Button>
              </div>
            )}
            {erreurRenommage && (
              <p id={`${id}-erreur-renommage`} role="alert" className="meta flex items-center gap-2 text-ink">
                <CircleAlert aria-hidden="true" className="size-4 shrink-0 text-danger" />
                {erreurRenommage}
              </p>
            )}
            {matiereChoisie && renommage !== null && (
              <div className="flex flex-col gap-1.5 rounded-md bg-surface p-3">
                <label htmlFor={`${id}-renommage`} className="label text-ink">
                  {TEXTES_DETAIL.nouveauNomMatiere}
                </label>
                <input
                  id={`${id}-renommage`}
                  type="text"
                  value={renommage}
                  maxLength={LONGUEUR_MAX_MATIERE}
                  aria-invalid={erreurRenommage ? true : undefined}
                  aria-describedby={erreurRenommage ? `${id}-erreur-renommage` : undefined}
                  onChange={(e) => {
                    setRenommage(e.target.value);
                    setErreurRenommage(null);
                  }}
                  className={CHAMP}
                />
                <div className="flex flex-wrap gap-3">
                  <Button
                    ref={declencheurRenommage}
                    type="button"
                    variant="secondary"
                    disabled={!renommagePossible}
                    onClick={() => setDialogueRenommage(true)}
                  >
                    {TEXTES_DETAIL.renommerAction}
                  </Button>
                  <Button type="button" variant="ghost" onClick={fermerRenommage}>
                    {TEXTES_DETAIL.annulerRenommage}
                  </Button>
                </div>
              </div>
            )}
          </div>

          <div className="flex flex-col gap-1.5">
            <label htmlFor={`${id}-categorie`} className="label text-ink">
              {TEXTES_DOCUMENTS.categorie}
            </label>
            <select
              id={`${id}-categorie`}
              value={categorie}
              required
              aria-required="true"
              onChange={(e) => setCategorie(e.target.value)}
              className={CHAMP}
            >
              {CATEGORIES.map((c) => (
                <option key={c} value={c}>
                  {TEXTES_DOCUMENTS.categories[c]}
                </option>
              ))}
            </select>
          </div>

          <div className="flex flex-col gap-1.5">
            <label htmlFor={`${id}-description`} className="label text-ink">
              {TEXTES_DOCUMENTS.description}
            </label>
            <textarea
              id={`${id}-description`}
              value={description}
              maxLength={LONGUEUR_MAX_DESCRIPTION}
              rows={3}
              aria-describedby={`${id}-compteur`}
              onChange={(e) => setDescription(e.target.value)}
              className={cn(CHAMP, "min-h-22 resize-y")}
            />
            <p id={`${id}-compteur`} className="meta text-ink-muted">
              {TEXTES_DOCUMENTS.compteur(description.length, LONGUEUR_MAX_DESCRIPTION)}
            </p>
          </div>
        </fieldset>

        {erreur && (
          <p ref={messageErreur} tabIndex={-1} role="alert" className="body flex items-center gap-2 text-ink outline-none">
            <CircleAlert aria-hidden="true" className="size-4 shrink-0 text-danger" />
            {erreur}
          </p>
        )}

        <div className="flex flex-wrap gap-3">
          <Button type="submit" disabled={!valide || !modifie || occupe} aria-busy={occupe || undefined}>
            {TEXTES_DETAIL.enregistrer}
          </Button>
          <Button type="button" variant="secondary" onClick={surFermer}>
            {TEXTES_DETAIL.annuler}
          </Button>
        </div>
      </form>

      {dialogueRenommage && matiereChoisie && (
        <DialogueConfirmation
          titre={TEXTES_DETAIL.dialogueRenommerTitre}
          texte={TEXTES_DETAIL.dialogueRenommerTexte(matiereChoisie.nb_documents)}
          libelleAction={TEXTES_DETAIL.renommerAction}
          occupe={renommageOccupe}
          declencheur={declencheurRenommage as RefObject<HTMLElement | null>}
          surConfirmer={() => void confirmerRenommage()}
          surAnnuler={() => setDialogueRenommage(false)}
        />
      )}
    </section>
  );
}
