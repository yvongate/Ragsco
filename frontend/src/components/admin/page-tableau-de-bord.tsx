"use client";

import { useState } from "react";
import Link from "next/link";
import { XCircle } from "lucide-react";
import { BadgeStatut } from "@/components/documents/badge-statut";
import { Button, buttonVariants } from "@/components/ui/button";
import { serieSurPeriode, type DocumentRecent, type Periode, type TableauDeBord } from "@/lib/admin/api";
import { formaterDateRelative } from "@/lib/admin/format";
import { TEXTES_PERIODE, TEXTES_TABLEAU_DE_BORD as T } from "@/lib/messages";
import { cn } from "@/lib/utils";
import { useAnnonces } from "./annonce-vive";
import { BlocCourbe } from "./bloc-courbe";
import { SelecteurPeriode } from "./selecteur-periode";
import { StatTile } from "./stat-tile";
import { useTableauDeBord } from "./use-tableau-de-bord";

function Squelette({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cn("pulse-lent rounded-md bg-border", className)} />;
}

export function SqueletteTableauDeBord() {
  return (
    <div role="status" aria-label={T.chargement} className="flex flex-col gap-6">
      <div className="grid grid-cols-[repeat(auto-fit,minmax(14rem,1fr))] gap-4">
        {[0, 1, 2, 3].map((i) => (
          <Squelette key={i} className="h-28 w-full" />
        ))}
      </div>
      <Squelette className="h-56 w-full" />
    </div>
  );
}

function TuileDocuments({ d }: { d: TableauDeBord["documents"] }) {
  return (
    <StatTile
      libelle={T.tuiles.documents}
      valeur={d.total}
      nom={T.nomDocuments(d)}
      pied={
        <Link
          href="/admin/documents"
          className="meta mt-1 inline-flex min-h-touch items-center self-start rounded-md font-semibold text-accent-ink underline underline-offset-2 outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
        >
          {T.voirDocuments}
        </Link>
      }
    >
      <li>{T.indexes(d.indexes)}</li>
      <li>{T.enCours(d.en_cours)}</li>
      <li className={cn("flex items-center gap-1.5", d.en_echec > 0 && "text-danger")}>
        {d.en_echec > 0 && <XCircle aria-hidden="true" className="size-3.5 shrink-0 [stroke-width:1.75]" />}
        {T.enEchec(d.en_echec)}
      </li>
      {d.en_attente > 0 && <li>{T.enAttente(d.en_attente)}</li>}
    </StatTile>
  );
}

function ActiviteRecente({ documents }: { documents: DocumentRecent[] }) {
  return (
    <section aria-labelledby="activite-recente" className="flex flex-col gap-3">
      <h2 id="activite-recente" className="title text-ink">
        {T.activiteTitre}
      </h2>
      {documents.length === 0 ? (
        <div className="flex flex-col items-start gap-3 rounded-lg border border-border bg-surface p-6">
          <p className="body text-ink">{T.aucunDocument}</p>
          <Link href="/admin/documents" className={buttonVariants({ variant: "primary" })}>
            {T.importer}
          </Link>
        </div>
      ) : (
        <ul aria-label={T.activiteListe} className="flex flex-col">
          {documents.map((d) => (
            <li key={d.id} className="border-b border-border">
              <Link
                href={`/admin/documents/${d.id}`}
                className="flex min-h-touch flex-wrap items-center gap-x-3 gap-y-1 rounded-md py-2 outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
              >
                <BadgeStatut statut={d.statut} />
                <span title={d.nom} className="body min-w-0 flex-1 basis-40 truncate text-ink">
                  {d.nom}
                </span>
                <time dateTime={d.date} className="meta tabular-nums text-ink-muted">
                  {formaterDateRelative(d.date)}
                </time>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Contenu({ donnees }: { donnees: TableauDeBord }) {
  const [periode, setPeriode] = useState<Periode>(30);
  const { annoncer, region } = useAnnonces();
  const sansActivite = donnees.sessions_creees === 0 && donnees.questions.total === 0;
  const changerPeriode = (p: Periode) => {
    setPeriode(p);
    annoncer(TEXTES_PERIODE.annonce(p));
  };
  return (
    <div className="flex flex-col gap-6">
      <div className="grid grid-cols-[repeat(auto-fit,minmax(14rem,1fr))] gap-4">
        <TuileDocuments d={donnees.documents} />
        {!sansActivite && (
          <>
            <StatTile
              libelle={T.tuiles.etudiants}
              valeur={donnees.etudiants.inscrits}
              nom={T.nomEtudiants(donnees.etudiants.inscrits, donnees.etudiants.desactives)}
            >
              {donnees.etudiants.desactives > 0 && <li>{T.dontDesactives(donnees.etudiants.desactives)}</li>}
            </StatTile>
            <StatTile libelle={T.tuiles.sessions} valeur={donnees.sessions_creees} nom={T.nomSessions(donnees.sessions_creees)} />
            <StatTile
              libelle={T.tuiles.questions}
              valeur={donnees.questions.total}
              nom={T.nomQuestions(donnees.questions.total, donnees.questions.sept_jours, donnees.questions.trente_jours)}
            >
              <li>{T.surSeptJours(donnees.questions.sept_jours)}</li>
              <li>{T.surTrenteJours(donnees.questions.trente_jours)}</li>
            </StatTile>
          </>
        )}
      </div>

      {sansActivite ? (
        <div className="rounded-lg border border-border bg-surface p-6">
          <p className="body text-ink">{T.aucuneActivite}</p>
        </div>
      ) : (
        <div className="flex flex-col gap-3">
          <SelecteurPeriode valeur={periode} surChangement={changerPeriode} />
          <BlocCourbe
            titre={T.graphiqueTitre}
            explication={T.graphiqueNote}
            colonneValeur={T.tuiles.questions}
            points={serieSurPeriode(donnees.serie_questions, periode)}
            periode={periode}
            annoncer={annoncer}
          />
        </div>
      )}

      <ActiviteRecente documents={donnees.documents_recents} />
      {region}
    </div>
  );
}

// Tableau de bord de l'administration (story 6.4) : chiffres exacts chargés à chaque ouverture, série « Questions par jour »
// (30 jours chargés une fois, 7 jours = leur fin), activité récente des Documents. Jamais de zéro trompeur ni de contenu de Session.
export function PageTableauDeBord() {
  const { etat, donnees, reessayer } = useTableauDeBord();
  return (
    <div className="flex flex-col gap-6">
      <h1 className="display text-ink">{T.titre}</h1>
      {etat === "chargement" && <SqueletteTableauDeBord />}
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
      {etat === "ok" && donnees && <Contenu donnees={donnees} />}
    </div>
  );
}
