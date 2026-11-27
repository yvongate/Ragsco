// Marqueurs de citation `[n]` du texte de la Réponse (story 3.9). Mêmes règles que le serveur
// (`backend/app/modules/chat/citations.py`, `traiter_marqueurs`), appliquées côté client aux nœuds TEXTE du
// Markdown (jamais au code ni au HTML : un bloc de code et un code en ligne ne sont pas des nœuds texte) :
//  - un groupe `[1]`, `[1, 2]`, `[1,2]`, `[ 1 ]`, `[1;2]` n'est une citation que si TOUS ses éléments sont des
//    entiers de 1 à 99 sans zéro initial ; `[0]`, `[0, 1]`, `[2024]`, `[007]`, `[a, b]` restent du texte intact ;
//  - reste aussi intact un groupe suivi de `(` ou `:` (lien ou définition Markdown) ou collé à un mot, à `_`, `)`
//    ou `]` (`tab[1]`) ; `]` ne compte pas quand il termine la citation qui précède immédiatement (`[1][2]`) ;
//  - dans un groupe de citation, les numéros absents des sources sont retirés ; sans aucun numéro connu, le
//    groupe est retiré avec les blancs qui le précèdent (« mot [9]. » donne « mot. »).
// Tant que les sources ne sont pas arrivées (génération), `connus` est vide : tous les marqueurs sont masqués.
// Les citations adjacentes (« [1][2] », « [1] [2] ») sont fusionnées en UNE citation de plusieurs numéros.

export type PieceTexte = { t: "texte"; v: string } | { t: "citation"; n: number[] };

const MARQUEUR = String.raw`\[[ \t]*([0-9]+(?:[ \t]*[,;][ \t]*[0-9]+)*)[ \t]*\]`;
const NUMERO_CITABLE = /^[1-9][0-9]?$/;
const SUIVI_PAR_PONCTUATION = ".,;:!?)…[]";
const ALPHANUMERIQUE = /[\p{L}\p{N}]/u;
const BLANC = /\s/;

function retirerBlancsDeFin(pieces: PieceTexte[]): void {
  while (pieces.length > 0) {
    const derniere = pieces[pieces.length - 1];
    if (derniere.t !== "texte") return;
    const reste = derniere.v.replace(/[ \t]+$/, "");
    if (reste !== "") {
      derniere.v = reste;
      return;
    }
    pieces.pop();
  }
}

function ajouterCitation(pieces: PieceTexte[], numeros: number[]): void {
  let k = pieces.length - 1;
  // Seuls des blancs entre deux citations : elles sont fusionnées (les blancs disparaissent).
  const entre = pieces[k];
  if (k > 0 && entre?.t === "texte" && /^[ \t]+$/.test(entre.v)) k -= 1;
  const precedente = pieces[k];
  if (precedente?.t === "citation") {
    pieces.length = k + 1;
    for (const n of numeros) if (!precedente.n.includes(n)) precedente.n.push(n);
    return;
  }
  pieces.push({ t: "citation", n: [...numeros] });
}

/**
 * Découpe la valeur d'un nœud texte en morceaux de texte et citations. `avantNoeud` et `apresNoeud` : caractère
 * qui précède et qui suit ce nœud dans le texte voisin (vide si le voisin n'est pas du texte).
 */
export function decouperMarqueurs(
  valeur: string,
  connus: ReadonlySet<number>,
  avantNoeud = "",
  apresNoeud = "",
): PieceTexte[] {
  const pieces: PieceTexte[] = [];
  const pousserTexte = (v: string) => {
    if (v !== "") pieces.push({ t: "texte", v });
  };
  let position = 0;
  let finCitation = -1;
  for (const m of valeur.matchAll(new RegExp(MARQUEUR, "g"))) {
    const debut = m.index;
    pousserTexte(valeur.slice(position, debut));
    position = debut + m[0].length;
    const chiffres = m[1].match(/[0-9]+/g) ?? [];
    const avant = debut > 0 ? valeur[debut - 1] : avantNoeud;
    const apres = position < valeur.length ? valeur[position] : apresNoeud;
    const colle =
      avant !== "" &&
      (ALPHANUMERIQUE.test(avant) || avant === "_" || avant === ")" || (avant === "]" && debut !== finCitation));
    if (!chiffres.every((c) => NUMERO_CITABLE.test(c)) || apres === "(" || apres === ":" || colle) {
      pousserTexte(m[0]); // pas une citation : jamais réécrit
      continue;
    }
    finCitation = position;
    const valides = [...new Set(chiffres.map(Number).filter((n) => connus.has(n)))];
    if (valides.length > 0) ajouterCitation(pieces, valides);
    else if (apres === "" || BLANC.test(apres) || SUIVI_PAR_PONCTUATION.includes(apres)) retirerBlancsDeFin(pieces);
  }
  pousserTexte(valeur.slice(position));
  return pieces;
}

/** Retire un marqueur encore incomplet à la fin du texte reçu (`[`, `[1`, `[1, `) pendant la génération. */
export function masquerMarqueurPartiel(texte: string): string {
  return texte.replace(/\[[0-9 \t,;]*$/, "");
}

interface NoeudMdast {
  type: string;
  value?: string;
  children?: NoeudMdast[];
  data?: Record<string, unknown>;
}

// Parents dont le contenu n'est jamais transformé : un bouton n'a pas sa place dans un lien.
const PARENTS_IGNORES = new Set([
  "link",
  "linkReference",
  "image",
  "imageReference",
  "definition",
  "code",
  "inlineCode",
  "html",
]);

// Caractère que le serveur verrait à la frontière d'un nœud voisin dans le Markdown source (le texte voisin
// lui-même, ou le délimiteur d'un nœud en ligne) : `**mot**[1]` ou `` `x`[1] `` restent des citations, mais
// `[lien](u)[1]` est collé (`)`), comme côté serveur. Vide si inconnu (début ou fin de bloc).
const BORDURE_FIN: Record<string, string> = {
  strong: "*",
  emphasis: "*",
  delete: "~",
  inlineCode: "`",
  link: ")",
  image: ")",
  linkReference: "]",
  imageReference: "]",
};
const BORDURE_DEBUT: Record<string, string> = {
  strong: "*",
  emphasis: "*",
  delete: "~",
  inlineCode: "`",
  link: "[",
  image: "!",
  linkReference: "[",
  imageReference: "!",
};

function dernierCaractere(n: NoeudMdast | undefined): string {
  if (!n) return "";
  if (n.type === "text") return n.value ? n.value.slice(-1) : "";
  return BORDURE_FIN[n.type] ?? "";
}
function premierCaractere(n: NoeudMdast | undefined): string {
  if (!n) return "";
  if (n.type === "text") return n.value ? n.value.charAt(0) : "";
  return BORDURE_DEBUT[n.type] ?? "";
}

function noeudCitation(numeros: number[]): NoeudMdast {
  // Nœud inconnu de mdast : `remark-rehype` le rend en `<span data-citation="1,3">` (jamais de HTML brut) ;
  // le composant `span` de `markdown.tsx` en fait un bouton.
  return { type: "citation", data: { hName: "span", hProperties: { dataCitation: numeros.join(",") } }, children: [] };
}

function traiter(parent: NoeudMdast, connus: ReadonlySet<number>): void {
  const enfants = parent.children;
  if (!enfants || PARENTS_IGNORES.has(parent.type)) return;
  const resultat: NoeudMdast[] = [];
  enfants.forEach((n, i) => {
    if (n.type !== "text" || typeof n.value !== "string") {
      traiter(n, connus);
      resultat.push(n);
      return;
    }
    const pieces = decouperMarqueurs(n.value, connus, dernierCaractere(enfants[i - 1]), premierCaractere(enfants[i + 1]));
    for (const p of pieces) resultat.push(p.t === "texte" ? { type: "text", value: p.v } : noeudCitation(p.n));
  });
  parent.children = resultat;
}

/**
 * Plugin remark : transforme les marqueurs `[n]` des nœuds texte en citations (nœuds `citation`). `numeros` :
 * numéros (`ordre`) des sources connues ; vide tant que `sources` n'est pas arrivé (marqueurs masqués).
 */
export function remarqueCitations({ numeros }: { numeros: ReadonlySet<number> }) {
  return (arbre: NoeudMdast) => traiter(arbre, numeros);
}

// Protégés : clôtures, code en ligne, bloc de code indenté (après une ligne vide) et lien complet `[texte](url)` (le texte
// d'un lien n'est jamais réécrit, comme à l'affichage où les liens ne sont pas transformés).
const CODE_PROTEGE =
  /(```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)|(?:^|\n\n)(?:(?: {4}|\t)[^\n]*(?:\n|$))+|`[^`\n]*`|\[(?:[^[\]\n]|\[[^\]\n]*\])*\]\([^)\n]*\))/;

/**
 * Réécriture d'un texte BRUT (repli sans mise en forme, copie de la Réponse) : mêmes règles que le serveur, mais jamais
 * dans un bloc de code (clôtures ``` ou ~~~ même non fermées, bloc indenté), un code en ligne ni un lien. Les citations connues restent des `[n]`.
 */
export function reecrireTexteBrut(texte: string, connus: ReadonlySet<number>): string {
  const segments = texte.split(CODE_PROTEGE); // indices impairs : code protégé
  return segments
    .map((seg, i) => {
      if (i % 2 === 1) return seg;
      const avant = i > 0 ? segments[i - 1].slice(-1) : "";
      const apres = i + 1 < segments.length ? segments[i + 1].charAt(0) : "";
      return decouperMarqueurs(seg, connus, avant, apres)
        .map((p) => (p.t === "texte" ? p.v : p.n.map((n) => `[${n}]`).join("")))
        .join("");
    })
    .join("");
}
