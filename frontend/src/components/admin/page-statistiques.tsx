"use client";

import type { ReactNode } from "react";
import { Button } from "@/components/ui/button";
import type { Periode, Statistiques } from "@/lib/admin/api";
import { TEXTES_GRAPHIQUES, TEXTES_PERIODE, TEXTES_STATISTIQUES as T } from "@/lib/messages";
import { cn } from "@/lib/utils";
import { useAnnonces } from "./annonce-vive";
import { BlocCourbe, libellePeriode } from "./bloc-courbe";
import { BlocGardeFous } from "./bloc-garde-fous";
import { BlocGraphique } from "./bloc-graphique";
import { GraphiqueBarres, type BarreClassement } from "./graphique-barres";
import { SelecteurPeriode } from "./selecteur-periode";
import { TableauAlternatif } from "./tableau-alternatif";
import { useStatistiques } from "./use-statistiques";

function Squelette({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cn("pulse-lent rounded-md bg-border", className)} />;
}

export function SqueletteStatistiques() {
  return (
    <div role="status" aria-label={T.chargement} className="flex flex-col gap-4">
      {[0, 1, 2, 3].map((i) => (
        <Squelette key={i} className="h-56 w-full" />
      ))}
    </div>
  );
}

/** Résumé chiffré d'un classement : « Cryptographie 149, Réseaux 120 » (noms complets, jamais tronqués). */
function resumeClassement(titre: string, lignes: BarreClassement[], periode: Periode): string {
  return TEXTES_GRAPHIQUES.resumeClassement(titre, periode, lignes.map((l) => `${l.nom} ${l.valeur}`).join(", "));
}

// Classement en barres horizontales et son alternative en tableau ; « données insuffisantes » et « vide » remplacent le graphique.
function BlocClassement({
  titre,
  explication,
  colonne,
  valeur,
  lignes,
  periode,
  suffisantes,
  annoncer,
  pied,
}: {
  titre: string;
  explication: string;
  colonne: string;
  valeur: string;
  lignes: BarreClassement[];
  periode: Periode;
  suffisantes: boolean;
  annoncer: (texte: string) => void;
  pied?: ReactNode;
}) {
  const message = !suffisantes ? T.insuffisant : lignes.length === 0 ? T.vide : undefined;
  return (
    <BlocGraphique
      titre={titre}
      periode={libellePeriode(periode)}
      explication={explication}
      annoncer={annoncer}
      message={message}
      pied={pied}
      graphique={<GraphiqueBarres lignes={lignes} resume={resumeClassement(titre, lignes, periode)} />}
      tableau={
        <TableauAlternatif
          nom={TEXTES_GRAPHIQUES.tableauDe(titre)}
          colonneLibelle={colonne}
          colonneValeur={valeur}
          lignes={lignes.map((l) => ({ cle: l.cle, libelle: l.nom, valeur: l.valeur }))}
        />
      }
    />
  );
}

function JamaisCites({ documents }: { documents: Statistiques["documents_jamais_cites"] }) {
  if (documents.length === 0) return null;
  return (
    <div className="flex flex-col gap-1 border-t border-border pt-3">
      <p className="body text-ink">
        {T.documents.jamaisCites}
      </p>
      <ul className="flex flex-col gap-0.5">
        {documents.map((d) => (
          <li key={d.document_id} className="body break-words text-ink">
            {d.nom}
            <span className="meta text-ink-muted"> ({d.matiere})</span>
          </li>
        ))}
      </ul>
      <p className="meta text-ink-muted">{T.documents.verifier}</p>
    </div>
  );
}

function Blocs({ donnees, periode, annoncer }: { donnees: Statistiques; periode: Periode; annoncer: (texte: string) => void }) {
  const suffisantes = donnees.donnees_suffisantes;
  const matieres = donnees.matieres.map((m) => ({ cle: m.matiere_id, nom: m.nom, valeur: m.questions }));
  const documents = donnees.documents.map((d) => ({ cle: d.document_id, nom: d.nom, valeur: d.citations }));
  const total = (titre: (n: number) => string, n: number) => <p className="body tabular-nums text-ink">{titre(n)}</p>;
  return (
    <>
      <BlocClassement
        titre={T.matieres.titre}
        explication={T.matieres.explication}
        colonne={T.matieres.colonne}
        valeur={T.matieres.valeur}
        lignes={matieres}
        periode={periode}
        suffisantes={suffisantes}
        annoncer={annoncer}
      />
      <BlocClassement
        titre={T.documents.titre}
        explication={T.documents.explication}
        colonne={T.documents.colonne}
        valeur={T.documents.valeur}
        lignes={documents}
        periode={periode}
        suffisantes={suffisantes}
        annoncer={annoncer}
        pied={suffisantes ? <JamaisCites documents={donnees.documents_jamais_cites} /> : undefined}
      />
      <BlocCourbe
        titre={T.questions.titre}
        explication={T.questions.explication}
        colonneValeur={T.questions.valeur}
        points={donnees.serie_questions}
        periode={periode}
        annoncer={annoncer}
        entete={suffisantes ? total(T.questions.total, donnees.totaux.questions) : undefined}
        message={suffisantes ? undefined : T.insuffisant}
      />
      <BlocCourbe
        titre={T.erreurs.titre}
        explication={T.erreurs.explication}
        colonneValeur={T.erreurs.valeur}
        points={donnees.serie_erreurs}
        periode={periode}
        annoncer={annoncer}
        entete={suffisantes ? total(T.erreurs.total, donnees.totaux.erreurs) : undefined}
        message={suffisantes ? undefined : T.insuffisant}
      />
    </>
  );
}

// Page Statistiques de l'administration (story 6.6) : quatre blocs (Matières, Documents, questions, erreurs) pour 7 ou 30 jours
// UTC, puis le bloc « Déclenchements de garde-fous » (story 6.7). Compteurs agrégés et anonymes seulement : aucune question individuelle n'est lisible.
export function PageStatistiques() {
  const { periode, setPeriode, etat, donnees, periodeAffichee, occupe, reessayer } = useStatistiques();
  const { annoncer, region } = useAnnonces();
  const changer = (p: Periode) => {
    setPeriode(p);
    annoncer(TEXTES_PERIODE.annonce(p));
  };
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <h1 className="display text-ink">{T.titre}</h1>
        <p className="body text-ink-muted">{T.entete}</p>
      </div>
      <SelecteurPeriode valeur={periode} surChangement={changer} />
      {etat === "chargement" && <SqueletteStatistiques />}
      {etat === "erreur" && (
        <div className="flex flex-wrap items-center gap-3">
          <p role="alert" className="body text-ink">
            {T.erreur}
          </p>
          <Button variant="secondary" onClick={reessayer}>
            {T.reessayer}
          </Button>
        </div>
      )}
      {etat === "ok" && donnees && (
        <div aria-busy={occupe || undefined} className="flex flex-col gap-4">
          <Blocs donnees={donnees} periode={periodeAffichee} annoncer={annoncer} />
          <BlocGardeFous periode={periode} annoncer={annoncer} />
        </div>
      )}
      {region}
    </div>
  );
}
