"use client";

import { tronquerAuMilieu } from "@/lib/admin/format";
import { useLargeur } from "./use-largeur";

export interface BarreClassement {
  cle: string;
  nom: string;
  valeur: number;
}

const HAUTEUR_LIGNE = 32;
const HAUTEUR_BARRE = 14;
const LARGEUR_VALEUR = 44;
const LARGEUR_CARACTERE = 7; // largeur moyenne d'un caractère de 12 px

// Barres horizontales d'un classement, dessinées à la main en SVG : un seul ton `accent-vis`, nom étiqueté directement à gauche de
// la barre (tronqué en son milieu s'il est long ; le nom complet est dans le résumé accessible et en infobulle), valeur en
// chiffres tabulaires à droite de la barre, aucune légende. Les noms sont du texte (échappé par React), jamais du HTML.
export function GraphiqueBarres({ lignes, resume }: { lignes: BarreClassement[]; resume: string }) {
  const [ref, largeur] = useLargeur<HTMLDivElement>();
  const colonneNoms = Math.min(220, Math.floor(largeur * 0.4));
  const longueurMax = Math.max(20, largeur - colonneNoms - LARGEUR_VALEUR - 8);
  const maximum = Math.max(1, ...lignes.map((l) => l.valeur));
  const maxCaracteres = Math.max(6, Math.floor((colonneNoms - 8) / LARGEUR_CARACTERE));
  const hauteur = lignes.length * HAUTEUR_LIGNE;
  return (
    <div ref={ref} className="w-full">
      <svg role="img" aria-label={resume} width={largeur} height={hauteur} viewBox={`0 0 ${largeur} ${hauteur}`} className="block max-w-full">
        {lignes.map((l, i) => {
          const centre = i * HAUTEUR_LIGNE + HAUTEUR_LIGNE / 2;
          const longueur = Math.max(2, Math.round((l.valeur / maximum) * longueurMax));
          return (
            <g key={l.cle}>
              <text x={0} y={centre + 4} textAnchor="start" className="fill-ink text-xs">
                <title>{l.nom}</title>
                {tronquerAuMilieu(l.nom, maxCaracteres)}
              </text>
              <rect x={colonneNoms} y={centre - HAUTEUR_BARRE / 2} width={longueur} height={HAUTEUR_BARRE} rx={2} className="fill-accent-vis" />
              <text x={colonneNoms + longueur + 6} y={centre + 4} textAnchor="start" className="fill-ink text-xs font-semibold tabular-nums">
                {l.valeur}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}
