"use client";

import { useId } from "react";
import { TriangleAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { BlocGardeFous as Bloc, GardeFous, Periode } from "@/lib/admin/api";
import { TEXTES_DECLENCHEMENTS as T, TEXTES_GRAPHIQUES, TEXTES_STATISTIQUES } from "@/lib/messages";
import { cn } from "@/lib/utils";
import { libellePeriode } from "./bloc-courbe";
import { BlocGraphique } from "./bloc-graphique";
import { StatTile } from "./stat-tile";
import { TableauAlternatif, type LigneAlternative } from "./tableau-alternatif";
import { useGardeFous } from "./use-garde-fous";

// Marqueur de hausse inhabituelle (story 6.7, UX-DR5) : icône `triangle-alert` teintée `warning` ET libellé en `ink` ; jamais la
// couleur seule, jamais un rouge ni une alerte modale. Relié à la tuile par `aria-describedby` (lu avec le total).
function MarqueurHausse({ id, rapport }: { id: string; rapport: number | null }) {
  return (
    <p id={id} data-testid="hausse-inhabituelle" className="body flex items-start gap-2 text-ink">
      <TriangleAlert aria-hidden="true" className="mt-0.5 size-5 shrink-0 text-warning [stroke-width:1.75]" />
      <span>{T.hausse(rapport)}</span>
    </p>
  );
}

function Tuile({ bloc }: { bloc: Bloc }) {
  const idHausse = useId();
  const libelle = T.tuiles[bloc.cle];
  return (
    <StatTile
      libelle={libelle}
      valeur={bloc.total}
      nom={T.nomTuile(libelle, bloc.total)}
      decritPar={bloc.hausse ? idHausse : undefined}
      pied={
        bloc.hausse ? (
          <MarqueurHausse id={idHausse} rapport={bloc.rapport} />
        ) : bloc.total === 0 ? (
          <p className="meta text-ink-muted">{T.aucun}</p>
        ) : undefined
      }
    />
  );
}

function lignesDuTableau(donnees: GardeFous): LigneAlternative[] {
  return [
    ...donnees.blocs.map((b) => ({ cle: b.cle, libelle: T.tuiles[b.cle], valeur: b.total })),
    ...(Object.keys(T.motifs) as (keyof typeof T.motifs)[]).map((m) => ({
      cle: `motif-${m}`,
      libelle: T.motifs[m],
      valeur: donnees.motifs_retrait[m],
    })),
    ...(Object.keys(T.autres) as (keyof typeof T.autres)[]).map((a) => ({
      cle: `autre-${a}`,
      libelle: T.autres[a],
      valeur: donnees.autres[a],
    })),
  ];
}

function Contenu({ donnees, periode, annoncer, occupe }: { donnees: GardeFous; periode: Periode; annoncer: (t: string) => void; occupe: boolean }) {
  const suffisantes = donnees.donnees_suffisantes;
  return (
    <div aria-busy={occupe || undefined}>
      <BlocGraphique
        titre={T.titre}
        periode={libellePeriode(periode)}
        explication={T.explication}
        annoncer={annoncer}
        message={suffisantes ? undefined : TEXTES_STATISTIQUES.insuffisant}
        graphique={
          <div className={cn("grid grid-cols-1 gap-3 min-[560px]:grid-cols-2")}>
            {donnees.blocs.map((b) => (
              <Tuile key={b.cle} bloc={b} />
            ))}
          </div>
        }
        tableau={
          <TableauAlternatif
            nom={TEXTES_GRAPHIQUES.tableauDe(T.titre)}
            colonneLibelle={T.colonne}
            colonneValeur={T.valeur}
            lignes={lignesDuTableau(donnees)}
          />
        }
      />
    </div>
  );
}

// Bloc « Déclenchements de garde-fous » de la page Statistiques (story 6.7) : quatre totaux agrégés de la période, hausse inhabituelle
// signalée sur la tuile concernée. Comptes seulement : ni texte de question, ni identifiant, ni adresse. Son erreur lui est propre.
export function BlocGardeFous({ periode, annoncer }: { periode: Periode; annoncer: (texte: string) => void }) {
  const { etat, donnees, periodeAffichee, occupe, reessayer } = useGardeFous(periode);
  if (etat === "chargement") {
    return <div role="status" aria-label={T.chargement} className="pulse-lent h-56 w-full rounded-md bg-border" />;
  }
  if (etat === "erreur" || !donnees) {
    return (
      <section className="flex flex-wrap items-center gap-3 rounded-lg border border-border bg-surface-raised p-4">
        <p role="alert" className="body text-ink">
          {T.erreur}
        </p>
        <Button variant="secondary" onClick={reessayer}>
          {T.reessayer}
        </Button>
      </section>
    );
  }
  return <Contenu donnees={donnees} periode={periodeAffichee} annoncer={annoncer} occupe={occupe} />;
}
