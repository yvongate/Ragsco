// Formats d'affichage des Documents : taille en Ko/Mo, date française, identifiant UUID.

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function estUuid(valeur: string | null | undefined): valeur is string {
  return typeof valeur === "string" && UUID.test(valeur);
}

const nombre = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 });

export function formaterTaille(octets: number): string {
  if (octets < 1024) return `${octets} o`;
  if (octets < 1024 * 1024) {
    const ko = Math.round((octets / 1024) * 10) / 10;
    // Juste sous 1 Mio, l'arrondi atteindrait 1 024 Ko : on passe à « 1,0 Mo ».
    if (ko >= 1024) return "1,0 Mo";
    return `${nombre.format(ko)} Ko`;
  }
  return `${nombre.format(octets / (1024 * 1024))} Mo`;
}

export function formaterDate(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("fr-FR", { timeZone: "Europe/Paris", day: "2-digit", month: "2-digit", year: "numeric" }).format(date);
}

export function formaterDateHeure(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("fr-FR", {
    timeZone: "Europe/Paris",
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(date);
}

export function nomSansExtension(nomFichier: string): string {
  const i = nomFichier.lastIndexOf(".");
  return i > 0 ? nomFichier.slice(0, i) : nomFichier;
}

const ETIQUETTES_FORMAT: Record<string, string> = { pdf: "PDF" };

/** Étiquette du format d'un Document, lue dans la donnée (repli : le code en majuscules). */
export function etiquetteFormat(format: string): string {
  return ETIQUETTES_FORMAT[format] ?? format.toUpperCase();
}
