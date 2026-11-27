// Présentation des étapes de recherche (story 3.7) : table par type d'étape, extensible (les étapes
// `verification` (story 5.8) et `web` (story 3.11) y sont présentes). Un type absent de la table
// (dont `generation`, qui n'affiche pas de ligne) est ignoré sans erreur.

import { Check, Globe, MessageCircleQuestion, RefreshCw, Search, SearchX, ShieldCheck, type LucideIcon } from "lucide-react";
import { TEXTES_ETAPES } from "@/lib/messages";
import type { EtapeRecue } from "@/lib/sessions/envoi";

export interface LigneEtape {
  cle: string;
  icone: LucideIcon;
  texte: string;
}

type Presentation = (e: EtapeRecue) => { icone: LucideIcon; texte: string } | null;

const PRESENTATION: Readonly<Record<string, Presentation>> = {
  analyse: () => ({ icone: MessageCircleQuestion, texte: TEXTES_ETAPES.analyse }),
  // Étape `recherche` portant `source: "web"` (story 3.11) : consultation du web, icône `globe`.
  recherche: (e) =>
    e.source === "web"
      ? { icone: Globe, texte: TEXTES_ETAPES.rechercheWeb }
      : { icone: Search, texte: TEXTES_ETAPES.recherche(e.nbDocuments) },
  // Étape `verification` (story 5.8) : « Vérification de la réponse », icône `shield-check`.
  verification: () => ({ icone: ShieldCheck, texte: TEXTES_ETAPES.verification }),
  // Reprise après un premier refus du contrôle : « Je vérifie et je reformule », icône `refresh-cw`.
  reprise: () => ({ icone: RefreshCw, texte: TEXTES_ETAPES.reprise }),
  notation: (e) => {
    // Charge incomplète : aucune ligne plutôt qu'un texte inventé.
    if (e.nbPassages === null) return null;
    return {
      icone: e.nbPassages === 0 ? SearchX : Check,
      texte: TEXTES_ETAPES.passages(e.nbPassages, e.nbDocuments),
    };
  },
};

/** Lignes à afficher, dans l'ordre de réception ; les étapes sans présentation sont ignorées. */
export function lignesEtapes(etapes: readonly EtapeRecue[]): LigneEtape[] {
  const lignes: LigneEtape[] = [];
  etapes.forEach((e, i) => {
    const p = Object.hasOwn(PRESENTATION, e.etape) ? PRESENTATION[e.etape](e) : null;
    if (p) lignes.push({ cle: `${i}-${e.etape}`, ...p });
  });
  return lignes;
}
