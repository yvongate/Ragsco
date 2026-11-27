import type { Profil } from "@/lib/auth/session";

/** Libellé affiché : le nom, sinon l'adresse e-mail. */
export function libelleProfil(profil: Pick<Profil, "nom" | "email">): string {
  return profil.nom?.trim() || profil.email;
}

// Premiers caractères perçus (clusters de graphèmes si disponibles, sinon points de code) :
// jamais de coupure au milieu d'une paire de substitution.
function premiers(texte: string, n: number): string[] {
  const segmenteur =
    typeof Intl !== "undefined" && "Segmenter" in Intl
      ? new Intl.Segmenter("fr", { granularity: "grapheme" })
      : null;
  const unites = segmenteur ? Array.from(segmenteur.segment(texte), (s) => s.segment) : Array.from(texte);
  return unites.slice(0, n);
}

/** Une ou deux initiales (nom en plusieurs mots, sinon début de l'adresse e-mail). */
export function initiales(profil: Pick<Profil, "nom" | "email">): string {
  const nom = profil.nom?.trim();
  if (nom) {
    const mots = nom.split(/\s+/).filter(Boolean);
    const lettres =
      mots.length > 1
        ? premiers(mots[0], 1).concat(premiers(mots[mots.length - 1], 1)).join("")
        : premiers(mots[0], 2).join("");
    return lettres.toLocaleUpperCase("fr");
  }
  const local = profil.email.replace(/[^\p{L}\p{N}\p{M}]/gu, "");
  return premiers(local, 2).join("").toLocaleUpperCase("fr") || "?";
}
