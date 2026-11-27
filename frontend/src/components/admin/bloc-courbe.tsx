"use client";

import type { ReactNode } from "react";
import type { Periode, PointJour } from "@/lib/admin/api";
import { formaterJourUtc } from "@/lib/admin/format";
import { TEXTES_GRAPHIQUES, TEXTES_PERIODE, TEXTES_TABLEAU_DE_BORD } from "@/lib/messages";
import { BlocGraphique } from "./bloc-graphique";
import { GraphiqueCourbe, pointMaximum } from "./graphique-courbe";
import { TableauAlternatif } from "./tableau-alternatif";

export function libellePeriode(periode: Periode): string {
  return `${periode === 7 ? TEXTES_PERIODE.septDerniers : TEXTES_PERIODE.trenteDerniers}, ${TEXTES_TABLEAU_DE_BORD.joursUtc}`;
}

/** Résumé chiffré (nom accessible du graphique) : « Questions par jour sur 30 jours : total 120, maximum 15 le 12/03. » */
export function resumeSerie(titre: string, points: PointJour[], periode: Periode): string {
  const haut = pointMaximum(points);
  if (!haut) return TEXTES_GRAPHIQUES.resumeCourbeVide(titre, periode);
  const total = points.reduce((somme, p) => somme + p.n, 0);
  return TEXTES_GRAPHIQUES.resumeCourbe(titre, periode, total, haut.n, formaterJourUtc(haut.jour));
}

// Courbe d'une série par jour (tableau de bord et page Statistiques) : graphique SVG et alternative en tableau (Jour, valeur).
export function BlocCourbe({
  titre,
  explication,
  colonneValeur,
  points,
  periode,
  annoncer,
  entete,
  message,
}: {
  titre: string;
  explication: string;
  colonneValeur: string;
  points: PointJour[];
  periode: Periode;
  annoncer: (texte: string) => void;
  entete?: ReactNode;
  message?: string;
}) {
  return (
    <BlocGraphique
      titre={titre}
      periode={libellePeriode(periode)}
      explication={explication}
      annoncer={annoncer}
      entete={entete}
      message={message}
      graphique={<GraphiqueCourbe points={points} resume={resumeSerie(titre, points, periode)} />}
      tableau={
        <TableauAlternatif
          nom={TEXTES_GRAPHIQUES.tableauDe(titre)}
          colonneLibelle={TEXTES_GRAPHIQUES.colonneJour}
          colonneValeur={colonneValeur}
          lignes={points.map((p) => ({ cle: p.jour, libelle: formaterJourUtc(p.jour, true), valeur: p.n }))}
        />
      }
    />
  );
}
