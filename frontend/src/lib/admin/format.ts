import { formaterDate } from "@/lib/documents/format";
import { formaterHeure } from "@/lib/etudiants/format";

// Formats d'affichage du tableau de bord et des statistiques. Les jours des compteurs sont des jours UTC (« AAAA-MM-JJ » reçu du
// serveur, jamais converti en fuseau local) ; l'activité des Documents s'affiche en heure de Paris.

const JOUR_UTC = /^(\d{4})-(\d{2})-(\d{2})$/;

/** « 12/03 » (jour et mois) ou « 12/03/2026 » (avec l'année) d'un jour UTC ; la valeur reçue est rendue telle quelle si elle est inattendue. */
export function formaterJourUtc(jour: string, avecAnnee = false): string {
  const m = JOUR_UTC.exec(jour);
  if (!m) return jour;
  return avecAnnee ? `${m[3]}/${m[2]}/${m[1]}` : `${m[3]}/${m[2]}`;
}

const FORMAT_JOUR_PARIS = new Intl.DateTimeFormat("fr-FR", { timeZone: "Europe/Paris", year: "numeric", month: "2-digit", day: "2-digit" });
const cleJour = (d: Date) => FORMAT_JOUR_PARIS.format(d);

function jourPrecedent(d: Date): string {
  const [jj, mm, aaaa] = cleJour(d).split("/").map(Number);
  return cleJour(new Date(Date.UTC(aaaa, mm - 1, jj, 12) - 24 * 3600 * 1000));
}

/** « à l'instant », « il y a 2 min », « il y a 3 h », « hier, 16 h 20 », puis la date. */
export function formaterDateRelative(iso: string, maintenant: Date = new Date()): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const minutes = Math.floor((maintenant.getTime() - date.getTime()) / 60_000);
  if (minutes < 1) return "à l'instant";
  if (minutes < 60) return `il y a ${minutes} min`;
  const jour = cleJour(date);
  if (jour === cleJour(maintenant)) return `il y a ${Math.floor(minutes / 60)} h`;
  if (jour === jourPrecedent(maintenant)) return `hier, ${formaterHeure(date)}`;
  return formaterDate(iso);
}

/** Coupe un nom long en son milieu (« Cours de rés…réseaux.pdf ») ; le nom complet reste disponible en alternative accessible. */
export function tronquerAuMilieu(nom: string, max: number): string {
  const lettres = Array.from(nom);
  if (lettres.length <= max || max < 5) return nom;
  const garde = max - 1;
  const debut = Math.ceil(garde / 2);
  return `${lettres.slice(0, debut).join("")}…${lettres.slice(lettres.length - (garde - debut)).join("")}`;
}
