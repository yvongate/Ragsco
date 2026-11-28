// Complément « Hors de vos cours » (story 9.3) : découpage du texte d'une réponse de l'assistant. Fonctions pures, dont la
// reconnaissance du marqueur suit `backend/app/modules/chat/complement.py`. Le serveur normalise le texte enregistré, mais
// le flux en direct porte le texte brut du modèle, d'où un nettoyage rejoué ici. Il diffère de celui du serveur dans du
// code : après rechargement, le rendu peut donc différer du direct (voir docs/technique/sessions-et-reponses.md).
// Jamais pour la question de l'étudiant.

import { masquerMarqueurPartiel } from "@/lib/sources/citations";

export const MARQUEUR_HORS_COURS = "[[HORS_COURS]]";

export interface PartiesReponse {
  /** Partie cours (marqueurs `[n]` intacts). Sans marqueur : le texte inchangé. */
  cours: string;
  /** Complément, sans aucun `[n]` hors code ; vide : aucun bloc. */
  complement: string;
  /** Le texte porte au moins un marqueur hors code, reconnu ou non. */
  porteMarqueur: boolean;
}

type Plage = readonly [number, number];

const CLOTURE = /^[ \t]{0,3}(`{3,}|~{3,})(.*)$/;
// À l'affichage, une clôture peut aussi être imbriquée dans une liste ou une citation.
const CLOTURE_AFFICHEE = /^[ \t>]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?(`{3,}|~{3,})(.*)$/;
const ELEMENT_DE_LISTE = /^[ \t]{0,3}(?:[-*+]|\d{1,9}[.)])[ \t]/;
// Définition du code côté serveur : un bloc ouvert au milieu d'une ligne compte aussi.
const CODE_SERVEUR = /```[\s\S]*?(?:```|$)|~~~[\s\S]*?(?:~~~|$)|`[^`\n]*`/g;

/** Codes en ligne d'une ligne : une suite de n accents graves se ferme par la suite suivante de même longueur. */
function codesEnLigne(ligne: string, debut: number, plages: Plage[]): void {
  const suites = [...ligne.matchAll(/`+/g)];
  for (let i = 0; i < suites.length; i++) {
    const j = suites.findIndex((s, k) => k > i && s[0].length === suites[i][0].length);
    if (j < 0) continue;
    plages.push([debut + suites[i].index, debut + suites[j].index + suites[j][0].length]);
    i = j;
  }
}

/** Intervalles de `texte` AFFICHÉS comme du code : blocs clôturés (même non fermés), blocs indentés, codes en ligne. */
function plagesDeCode(texte: string): Plage[] {
  const plages: Plage[] = [];
  let position = 0;
  let ouverte = "";
  let debutBloc = 0;
  let apresVide = true;
  let indente = false;
  let dansUneListe = false;
  for (const ligne of texte.split("\n")) {
    const fin = position + ligne.length;
    const nue = ligne.replace(/\r$/, "");
    const cloture = CLOTURE_AFFICHEE.exec(nue);
    if (ouverte) {
      if (cloture && cloture[1].startsWith(ouverte) && cloture[2].trim() === "") {
        plages.push([debutBloc, fin]);
        ouverte = "";
      }
    } else if (nue.trim() === "") {
      apresVide = true;
    } else if (/^(?: {4}|\t)/.test(nue) && !dansUneListe && (apresVide || indente)) {
      plages.push([position, fin]);
      indente = true;
      apresVide = false;
    } else {
      if (ELEMENT_DE_LISTE.test(nue)) dansUneListe = true;
      else if (apresVide && !/^[ \t]/.test(nue)) dansUneListe = false;
      indente = false;
      apresVide = false;
      // Une clôture d'accents graves ne porte aucun accent grave après elle (sinon c'est un code en ligne).
      if (cloture && !(cloture[1].startsWith("`") && cloture[2].includes("`"))) {
        ouverte = cloture[1];
        debutBloc = position;
      } else {
        codesEnLigne(nue, position, plages);
      }
    }
    position = fin + 1;
  }
  if (ouverte) plages.push([debutBloc, texte.length]);
  return plages;
}

const dansUnePlage = (plages: readonly Plage[], position: number) => plages.some(([a, b]) => a <= position && position < b);

/** `position` est-elle dans du code, au sens du serveur (`_dans_un_bloc_de_code`, échec fermé) ? */
function dansDuCodeServeur(texte: string, position: number): boolean {
  let ouverte = "";
  for (const ligne of texte.slice(0, position).split("\n").slice(0, -1)) {
    const trouve = CLOTURE.exec(ligne.replace(/\r+$/, ""));
    if (!trouve) continue;
    if (!ouverte) ouverte = trouve[1];
    else if (trouve[1].startsWith(ouverte) && trouve[2].trim() === "") ouverte = "";
  }
  if (ouverte) return true;
  return [...texte.matchAll(CODE_SERVEUR)].some((m) => m.index <= position && position < m.index + m[0].length);
}

/** `texte` sans aucun marqueur hors code : une ligne qui ne porte que lui disparaît entière. */
function retirerMarqueur(texte: string): string {
  for (;;) {
    const code = plagesDeCode(texte);
    let position = texte.indexOf(MARQUEUR_HORS_COURS);
    while (position >= 0 && dansUnePlage(code, position)) position = texte.indexOf(MARQUEUR_HORS_COURS, position + 1);
    if (position < 0) return texte; // un retrait peut en reformer un : on recommence jusqu'à épuisement
    let debut = position;
    let fin = position + MARQUEUR_HORS_COURS.length;
    const debutLigne = texte.lastIndexOf("\n", position - 1) + 1;
    const saut = texte.indexOf("\n", fin);
    const finLigne = saut < 0 ? texte.length : saut;
    if (texte.slice(position === 0 ? 0 : debutLigne, position).trim() === "" && texte.slice(fin, finLigne).trim() === "") {
      debut = position === 0 ? 0 : debutLigne;
      fin = saut < 0 ? texte.length : saut + 1;
    }
    texte = texte.slice(0, debut) + texte.slice(fin);
  }
}

/** Retire un début de marqueur (au moins `[[`) qui termine le texte, hors code. */
function masquerDebutMarqueur(texte: string): string {
  for (let n = MARQUEUR_HORS_COURS.length - 1; n >= 2; n--) {
    if (!texte.endsWith(MARQUEUR_HORS_COURS.slice(0, n))) continue;
    const position = texte.length - n;
    return dansUnePlage(plagesDeCode(texte), position) ? texte : texte.slice(0, position);
  }
  return texte;
}

const NUMEROS = /\[[ \t]*([0-9]+(?:[ \t]*[,;][ \t]*[0-9]+)*)[ \t]*\]/g;
const NUMERO_CITABLE = /^[1-9][0-9]?$/;

/** Le `)` qui précède `position` ferme-t-il une parenthèse de prose (ouverte après une espace ou au début) ? */
function apresParentheseDeProse(texte: string, position: number): boolean {
  let profondeur = 0;
  for (let i = position - 1; i >= 0; i--) {
    if (texte[i] === ")") profondeur++;
    else if (texte[i] === "(" && --profondeur === 0) return i === 0 || /\s/.test(texte[i - 1]);
  }
  return false;
}

/** Retrait de tous les marqueurs de citation hors code (règles de `citations.traiter_marqueurs` sans aucune source). */
function retirerNumeros(texte: string): string {
  const code = plagesDeCode(texte);
  let resultat = "";
  let position = 0;
  let finCitation = -1;
  for (const m of texte.matchAll(NUMEROS)) {
    const debut = m.index;
    const fin = debut + m[0].length;
    if (dansUnePlage(code, debut)) continue;
    const avant = debut > 0 ? texte[debut - 1] : "";
    const apres = texte.charAt(fin);
    const colle =
      /[\p{L}\p{N}_]/u.test(avant) ||
      (avant === ")" && !apresParentheseDeProse(texte, debut)) ||
      (avant === "]" && debut !== finCitation);
    if (!(m[1].match(/[0-9]+/g) ?? []).every((c) => NUMERO_CITABLE.test(c)) || apres === "(" || apres === ":" || colle) continue;
    finCitation = fin;
    resultat += texte.slice(position, debut);
    position = fin;
    if (apres === "" || /\s/.test(apres) || ".,;:!?)…[]".includes(apres)) resultat = resultat.replace(/[ \t]+$/, "");
  }
  return resultat + texte.slice(position);
}

/** `masquerMarqueurPartiel` pour le complément, sauf quand la fin du texte est dans du code (`x = [1, 2`). */
function masquerNumeroPartiel(texte: string): string {
  const masque = masquerMarqueurPartiel(texte);
  return masque !== texte && dansUnePlage(plagesDeCode(texte), masque.length) ? texte : masque;
}

const sansLignesVidesAuBord = (texte: string) => texte.replace(/^(?:[ \t\r]*\n)+/, "").trimEnd();
const LIGNE_DE_CLOTURE = /^[ \t]{0,3}(?:`{3,}|~{3,})[ \t]*[\w+-]*[ \t\r]*$/gm;

/** Complément sans numéro ni marqueur ; sans aucune lettre ni aucun chiffre, il compte pour vide. */
function nettoyerComplement(texte: string): string {
  for (let propre = retirerMarqueur(retirerNumeros(texte)); propre !== texte; propre = retirerMarqueur(retirerNumeros(texte))) {
    texte = propre;
  }
  if (!/[\p{L}\p{N}]/u.test(texte.replace(LIGNE_DE_CLOTURE, ""))) return "";
  return sansLignesVidesAuBord(texte);
}

/**
 * Découpe le texte d'une réponse de l'assistant. Le marqueur n'est reconnu que s'il apparaît exactement une fois, seul sur
 * sa ligne (trois espaces avant au plus) et hors bloc de code ; sinon aucun complément, et chaque occurrence hors code est
 * retirée. `partielle` (génération, réponse interrompue ou en erreur) : un début de marqueur en fin de texte est masqué.
 */
export function decouperReponse(texte: string, { partielle = false }: { partielle?: boolean } = {}): PartiesReponse {
  // Ni marqueur ni début de marqueur : texte rendu exactement tel quel.
  if (!texte.includes("[[")) return { cours: texte, complement: "", porteMarqueur: false };
  const recu = partielle ? masquerDebutMarqueur(texte) : texte;
  const position = recu.indexOf(MARQUEUR_HORS_COURS);
  if (position < 0) return { cours: recu, complement: "", porteMarqueur: false };
  if (position === recu.lastIndexOf(MARQUEUR_HORS_COURS)) {
    const debut = recu.lastIndexOf("\n", position) + 1;
    const saut = recu.indexOf("\n", position);
    const fin = saut < 0 ? recu.length : saut;
    const avant = recu.slice(debut, position);
    const apres = recu.slice(position + MARQUEUR_HORS_COURS.length, fin);
    if (/^ {0,3}$/.test(avant) && apres.trim() === "" && !dansDuCodeServeur(recu, position)) {
      const suite = recu.slice(fin + 1);
      return {
        cours: sansLignesVidesAuBord(recu.slice(0, debut)),
        complement: nettoyerComplement(partielle ? masquerNumeroPartiel(suite) : suite),
        porteMarqueur: true,
      };
    }
  }
  const sans = retirerMarqueur(recu);
  if (sans === recu) return { cours: recu, complement: "", porteMarqueur: false }; // seulement dans du code
  return { cours: sansLignesVidesAuBord(sans), complement: "", porteMarqueur: true };
}
