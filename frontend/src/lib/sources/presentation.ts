// Présentation des Sources d'une Réponse (story 3.9) : fonctions pures, sans DOM.

import { TEXTES_SOURCES } from "@/lib/messages";
import { estUrlHttp } from "@/lib/markdown-assaini";
import type { SourceCiteeFlux } from "@/lib/sse/evenements";

/** Source affichée : `SourceCitee` de l'événement `sources` ou de `GET …/messages` (même schéma). */
export type SourceAffichee = SourceCiteeFlux;

/**
 * Sources de COURS (type `cours` ou `visuel`) triées par `ordre`, sans doublon d'`ordre`. Les Sources web
 * (story 3.11) ont leur propre groupe : `sourcesWeb`, jamais mêlées aux cours.
 */
export function sourcesDeCours(liste: readonly SourceCiteeFlux[] | null | undefined): SourceAffichee[] {
  return retenir(liste, (s) => s.type === "cours" || s.type === "visuel");
}

/** Sources WEB (type `web`) triées par `ordre`, sans doublon d'`ordre` (la numérotation continue celle des cours). */
export function sourcesWeb(liste: readonly SourceCiteeFlux[] | null | undefined): SourceAffichee[] {
  return retenir(liste, (s) => s.type === "web");
}

/**
 * Toutes les Sources citables d'une Réponse : cours PUIS web (ordre du panneau et des citations `[n]`). Un `ordre`
 * déjà pris par un cours n'est jamais repris par une Source web (la Source de cours est conservée, la web écartée).
 */
export function sourcesCitables(liste: readonly SourceCiteeFlux[] | null | undefined): SourceAffichee[] {
  const cours = sourcesDeCours(liste);
  const pris = new Set(cours.map((s) => s.ordre));
  return [...cours, ...sourcesWeb(liste).filter((s) => !pris.has(s.ordre))];
}

function retenir(liste: readonly SourceCiteeFlux[] | null | undefined, garder: (s: SourceCiteeFlux) => boolean) {
  const vues = new Set<number>();
  const retenues: SourceAffichee[] = [];
  for (const s of liste ?? []) {
    if (!garder(s) || !Number.isInteger(s.ordre) || vues.has(s.ordre)) continue;
    vues.add(s.ordre);
    retenues.push(s);
  }
  return retenues.sort((a, b) => a.ordre - b.ordre);
}

const sansWww = (h: string): string => h.trim().toLowerCase().replace(/^www\./, "");

/** URL `http(s)` analysable ; `null` sinon. */
function urlAnalysee(url: string | null | undefined): URL | null {
  if (!estUrlHttp(url)) return null;
  try {
    return new URL(url as string);
  } catch {
    return null;
  }
}

/**
 * Domaine affiché d'une Source web : celui du serveur s'il correspond au nom d'hôte réel de l'URL (insensible à la
 * casse, `www.` facultatif) ; en cas de désaccord, le nom d'hôte RÉEL de l'URL (jamais un domaine qui ne serait pas
 * celui du lien). Repli accepté : `domaine` vide, le nom d'hôte de l'URL (sans `www.`) ; sans URL valide, le domaine
 * du serveur tel quel (aucun lien n'est actif dans ce cas).
 */
export function domaineWeb(source: Pick<SourceAffichee, "domaine" | "url">): string {
  const domaine = typeof source.domaine === "string" ? source.domaine.trim() : "";
  const u = urlAnalysee(source.url);
  if (u === null) return domaine;
  const hote = sansWww(u.hostname);
  if (domaine === "" || sansWww(domaine) !== hote) return hote;
  return domaine;
}

/**
 * URL à ouvrir pour une Source web : `http(s)` seulement (revérifié ici), sans identifiants (`user:pass@`) et dont
 * l'hôte correspond au `domaine` affiché ; sinon `null` (aucun lien actif).
 */
export function urlWebSure(source: Pick<SourceAffichee, "url"> & Partial<Pick<SourceAffichee, "domaine">>): string | null {
  const u = urlAnalysee(source.url);
  if (u === null || u.username !== "" || u.password !== "") return null;
  const domaine = typeof source.domaine === "string" ? source.domaine.trim() : "";
  if (domaine !== "" && sansWww(domaine) !== sansWww(u.hostname)) return null;
  return source.url as string;
}

/** Titre affiché d'une Source : le nom figé du Document (ou de la page web), ou un nom de repli s'il est vide. */
export function titreAffiche(source: Pick<SourceAffichee, "titre"> & Partial<Pick<SourceAffichee, "type">>): string {
  if (source.titre.trim() !== "") return source.titre;
  return source.type === "web" ? TEXTES_SOURCES.webSansTitre : TEXTES_SOURCES.documentSansTitre;
}

/**
 * Source de cours dont le Document a été supprimé (story 3.14, `etat = "document_supprime"`). Jamais vrai pour une
 * Source web ; un `etat` absent (anciens flux) vaut `disponible`. Le serveur ne renvoie alors ni extrait ni image : rien
 * n'est rendu de ces champs même s'ils étaient présents.
 */
export function estDocumentSupprime(source: Pick<SourceAffichee, "type"> & Partial<Pick<SourceAffichee, "etat">>): boolean {
  return source.type !== "web" && source.etat === "document_supprime";
}

/**
 * Index de la Source à ouvrir en partant de `depuis` dans le sens `sens` (-1 Précédent, +1 Suivant) : les Sources
 * « document supprimé » sont sautées (elles n'ont pas de panneau d'extrait) ; `null` s'il n'y en a plus de ce côté.
 */
export function indexNavigable(sources: readonly SourceAffichee[], depuis: number, sens: 1 | -1): number | null {
  for (let i = depuis + sens; i >= 0 && i < sources.length; i += sens) {
    if (!estDocumentSupprime(sources[i])) return i;
  }
  return null;
}

/**
 * Nom accessible d'une citation ou d'une Source : « Source 1 : titre, page 12 », « Source 6 : titre, domaine » ou
 * « Source 2 : titre, document supprimé ».
 */
export function nomAccessibleSource(source: SourceAffichee): string {
  if (estDocumentSupprime(source)) return TEXTES_SOURCES.nomSourceSupprimee(source.ordre, titreAffiche(source));
  return source.type === "web"
    ? TEXTES_SOURCES.nomSourceWeb(source.ordre, titreAffiche(source), domaineWeb(source))
    : TEXTES_SOURCES.nomSource(source.ordre, titreAffiche(source), numeroDePage(source.page_ou_section));
}

/** Numéro de page de `page_ou_section` (« p. 12 » ou « p. 12, Section ») ; nul si inconnu (jamais « p. 0 »). */
export function numeroDePage(pageOuSection: string | null | undefined): number | null {
  const m = /^\s*p\.\s*(\d{1,6})\b/i.exec(pageOuSection ?? "");
  if (!m) return null;
  const n = Number(m[1]);
  return n >= 1 ? n : null;
}

/** Section de `page_ou_section` (« p. 12, Section » donne « Section »), nulle sinon. */
export function sectionDe(pageOuSection: string | null | undefined): string | null {
  const m = /^\s*p\.\s*\d+\s*,\s*([\s\S]+)$/i.exec(pageOuSection ?? "");
  return m ? m[1].trim() || null : null;
}

/**
 * Coupe un nom de document pour une troncature AU MILIEU : `debut` se tronque (points de suspension CSS), `fin`
 * (extension et fin du nom) reste toujours visible. Concaténés, les deux donnent le nom complet.
 */
export function coupureAuMilieu(nom: string): { debut: string; fin: string } {
  if (nom.length <= 12) return { debut: nom, fin: "" };
  const extension = /.{0,4}\.[A-Za-z0-9]{1,5}$/.exec(nom);
  const taille = extension ? extension[0].length : 6;
  return { debut: nom.slice(0, nom.length - taille), fin: nom.slice(nom.length - taille) };
}

function lignesNecessaires(largeurs: readonly number[], conteneur: number, ecart: number): number {
  let lignes = 1;
  let x = 0;
  for (const brute of largeurs) {
    const w = Math.min(brute, conteneur);
    if (x === 0) x = w;
    else if (x + ecart + w <= conteneur) x += ecart + w;
    else {
      lignes += 1;
      x = w;
    }
  }
  return lignes;
}

/**
 * Nombre de chips à garder visibles pour tenir sur `lignes` lignes (bouton « +N sources » compris), ou `null`
 * si tout tient (ou si rien n'est mesurable). Simule le retour à la ligne : chaque chip prend sa largeur
 * (au plus celle du conteneur), séparée de 8 px.
 */
export function nombreChipsVisibles(
  largeurs: readonly number[],
  largeurBouton: number,
  largeurConteneur: number,
  ecart = 8,
  lignes = 2,
): number | null {
  if (largeurConteneur <= 0) return null;
  if (lignesNecessaires(largeurs, largeurConteneur, ecart) <= lignes) return null;
  for (let k = largeurs.length - 1; k >= 1; k--) {
    if (lignesNecessaires([...largeurs.slice(0, k), largeurBouton], largeurConteneur, ecart) <= lignes) return k;
  }
  return 1;
}
