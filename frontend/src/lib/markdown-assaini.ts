// Assainissement du rendu Markdown des Réponses (AR-17) : aucune dépendance au DOM, testable seule.

// Caractères de contrôle, espaces (ASCII et Unicode) et caractères invisibles : leur présence dans une
// adresse est un signe d'obfuscation (« java\tscript: », « jav&#x09;ascript: » une fois décodé…).
const car = (n: number) => String.fromCharCode(n);
const INTERDITS_DANS_URL = new RegExp(
  String.raw`[\s\x00-\x1f\x7f-\x9f\xad${car(0x200b)}-${car(0x200f)}${car(0x2028)}${car(0x2029)}${car(0x2060)}${car(0xfeff)}]`,
);

/**
 * Vrai seulement pour une adresse `http(s)://hôte…` bien formée, sans espace ni caractère de contrôle.
 * Tout le reste (javascript:, data:, vbscript:, mailto:, adresses relatives, schémas obfusqués par
 * espaces, encodage ou casse) est refusé et affiché en texte brut.
 */
export function estUrlHttp(url: string | null | undefined): boolean {
  if (typeof url !== "string" || url === "") return false;
  if (INTERDITS_DANS_URL.test(url)) return false;
  if (!/^https?:\/\/[^/?#]/i.test(url)) return false;
  try {
    const u = new URL(url);
    return (u.protocol === "http:" || u.protocol === "https:") && u.hostname !== "";
  } catch {
    return false;
  }
}

interface NoeudMdast {
  type: string;
  value?: string;
  children?: NoeudMdast[];
}

const PARENTS_EN_LIGNE = new Set([
  "paragraph",
  "heading",
  "emphasis",
  "strong",
  "delete",
  "link",
  "linkReference",
  "tableCell",
]);

function convertir(parent: NoeudMdast): void {
  const enfants = parent.children;
  if (!enfants) return;
  parent.children = enfants.map((n) => {
    if (n.type === "html") {
      const texte: NoeudMdast = { type: "text", value: n.value ?? "" };
      return PARENTS_EN_LIGNE.has(parent.type) ? texte : { type: "paragraph", children: [texte] };
    }
    convertir(n);
    return n;
  });
}

/**
 * Plugin remark : tout HTML brut (bloc ou en ligne) devient du texte littéral. Rien n'est interprété
 * (jamais de `rehype-raw`) et rien ne disparaît en silence : `<script>` s'affiche tel quel, inerte.
 */
export function remarqueHtmlEnTexte() {
  return (arbre: NoeudMdast) => convertir(arbre);
}

/** Plafond de taille du rendu Markdown (caractères) : au-delà, texte brut. */
export const MAX_CARACTERES_MARKDOWN = 100_000;
/** Plafond d'imbrication (niveaux de citation ou de liste) : au-delà, texte brut. */
export const MAX_PROFONDEUR_MARKDOWN = 12;

/**
 * Limites du rendu Markdown : `"taille"` (trop long), `"profondeur"` (citations ou listes trop imbriquées,
 * ex. 10 000 `>`) ou `null`. Les blocs de code (clôtures ``` et ~~~) ne comptent pas. Linéaire, sans récursion.
 */
const SAUT_DE_LIGNE = String.fromCharCode(10);

export function limiteMarkdownDepassee(texte: string): "taille" | "profondeur" | null {
  if (texte.length > MAX_CARACTERES_MARKDOWN) return "taille";
  let clos = false;
  for (const ligne of texte.split(SAUT_DE_LIGNE)) {
    if (/^ {0,3}(?:`{3,}|~{3,})/.test(ligne)) {
      clos = !clos;
      continue;
    }
    if (clos) continue;
    const prefixe = /^[\s>]*/.exec(ligne)?.[0] ?? "";
    let chevrons = 0;
    for (const c of prefixe) if (c === ">") chevrons++;
    if (chevrons > MAX_PROFONDEUR_MARKDOWN) return "profondeur";
    const liste = /^(?:[\s>]*(?:[-*+]|\d{1,9}[.)])\s+)+/.exec(ligne)?.[0];
    if (liste) {
      const marques = liste.match(/(?:[-*+]|\d{1,9}[.)])\s/g)?.length ?? 0;
      const indentation = (/^\s*/.exec(liste)?.[0] ?? "").replace(/[^ ]/g, "    ").length;
      if (marques + Math.floor(indentation / 2) > MAX_PROFONDEUR_MARKDOWN) return "profondeur";
    }
  }
  return null;
}
