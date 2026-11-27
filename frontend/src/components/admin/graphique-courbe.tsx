"use client";

import type { PointJour } from "@/lib/admin/api";
import { formaterJourUtc } from "@/lib/admin/format";
import { useLargeur } from "./use-largeur";

const HAUTEUR = 200;
const MARGE = { haut: 22, droite: 24, bas: 28, gauche: 36 };

/** Point le plus haut d'une série ; le plus récent en cas d'égalité. */
export function pointMaximum(points: PointJour[]): PointJour | null {
  let meilleur: PointJour | null = null;
  for (const p of points) if (meilleur === null || p.n >= meilleur.n) meilleur = p;
  return meilleur;
}

// Courbe d'une seule série, dessinée à la main en SVG (aucune bibliothèque, aucun style en ligne : attributs SVG et classes).
// Un seul ton `accent-vis`, grille `border`, marqueurs ronds sur chaque point (lecture par la forme), étiquettes directes du
// dernier et du plus haut point, valeurs en chiffres tabulaires. Le graphique est une image nommée par un résumé chiffré ; son
// alternative est le tableau du bloc parent. Largeur : celle du conteneur (aucun défilement horizontal de page).
export function GraphiqueCourbe({ points, resume }: { points: PointJour[]; resume: string }) {
  const [ref, largeur] = useLargeur<HTMLDivElement>();
  const trace = largeur - MARGE.gauche - MARGE.droite;
  const hauteurUtile = HAUTEUR - MARGE.haut - MARGE.bas;
  const maximum = Math.max(1, ...points.map((p) => p.n));
  const x = (i: number) => MARGE.gauche + (points.length === 1 ? trace / 2 : (i / (points.length - 1)) * trace);
  const y = (n: number) => MARGE.haut + hauteurUtile - (n / maximum) * hauteurUtile;
  const haut = pointMaximum(points);
  const indexHaut = haut ? points.lastIndexOf(haut) : -1;
  const indexDernier = points.length - 1;
  const etiquettes = [...new Set([indexHaut, indexDernier])].filter((i) => i >= 0);
  const ancre = (px: number) => (px < MARGE.gauche + 14 ? "start" : px > largeur - MARGE.droite - 14 ? "end" : "middle");
  const lignes = [0, maximum / 2, maximum];

  return (
    <div ref={ref} className="w-full">
      <svg role="img" aria-label={resume} width={largeur} height={HAUTEUR} viewBox={`0 0 ${largeur} ${HAUTEUR}`} className="block max-w-full">
        {lignes.map((v) => (
          <line key={v} x1={MARGE.gauche} x2={largeur - MARGE.droite} y1={y(v)} y2={y(v)} className="stroke-border" strokeWidth={1} />
        ))}
        <text x={MARGE.gauche - 6} y={y(0) + 4} textAnchor="end" className="fill-ink-muted text-xs tabular-nums">
          0
        </text>
        <text x={MARGE.gauche - 6} y={y(maximum) + 4} textAnchor="end" className="fill-ink-muted text-xs tabular-nums">
          {maximum}
        </text>
        {points.length > 1 && (
          <polyline
            fill="none"
            className="stroke-accent-vis"
            strokeWidth={2}
            strokeLinejoin="round"
            strokeLinecap="round"
            points={points.map((p, i) => `${x(i)},${y(p.n)}`).join(" ")}
          />
        )}
        {points.map((p, i) => (
          <circle key={p.jour} cx={x(i)} cy={y(p.n)} r={etiquettes.includes(i) ? 4.5 : 3} className="fill-surface-raised stroke-accent-vis" strokeWidth={2} />
        ))}
        {etiquettes.map((i) => (
          <text key={`e${i}`} x={x(i)} y={y(points[i].n) - 9} textAnchor={ancre(x(i))} className="fill-ink text-xs font-semibold tabular-nums">
            {points[i].n}
          </text>
        ))}
        {points.length > 0 && (
          <>
            <text x={MARGE.gauche} y={HAUTEUR - 8} textAnchor="start" className="fill-ink-muted text-xs tabular-nums">
              {formaterJourUtc(points[0].jour)}
            </text>
            {points.length > 1 && (
              <text x={largeur - MARGE.droite} y={HAUTEUR - 8} textAnchor="end" className="fill-ink-muted text-xs tabular-nums">
                {formaterJourUtc(points[indexDernier].jour)}
              </text>
            )}
          </>
        )}
      </svg>
    </div>
  );
}
