import { formaterDate } from "@/lib/documents/format";
import { TEXTES_ETUDIANTS } from "@/lib/messages";

// Dernière connexion relative : « Aujourd'hui, 9 h 02 », « Hier, 21 h 40 », puis la date. Jours et heures de Paris.

const FUSEAU = "Europe/Paris";

const FORMAT_JOUR = new Intl.DateTimeFormat("fr-FR", { timeZone: FUSEAU, year: "numeric", month: "2-digit", day: "2-digit" });
const FORMAT_HEURE = new Intl.DateTimeFormat("fr-FR", { timeZone: FUSEAU, hour: "numeric", minute: "2-digit", hourCycle: "h23" });

/** « 9 h 02 » (heure sans zéro de tête, minutes sur deux chiffres). */
export function formaterHeure(date: Date): string {
  const parties = FORMAT_HEURE.formatToParts(date);
  const heure = parties.find((p) => p.type === "hour")?.value ?? "0";
  const minute = parties.find((p) => p.type === "minute")?.value ?? "00";
  return `${Number(heure)} h ${minute}`;
}

/** Clé du jour de Paris (« JJ/MM/AAAA »), identique pour deux instants du même jour civil. */
const cleJour = (date: Date) => FORMAT_JOUR.format(date);

/** Le jour civil de Paris précédant celui de `date` (midi UTC du jour moins 24 h : insensible aux changements d'heure). */
function jourPrecedent(date: Date): string {
  const [jj, mm, aaaa] = cleJour(date).split("/").map(Number);
  return cleJour(new Date(Date.UTC(aaaa, mm - 1, jj, 12) - 24 * 3600 * 1000));
}

export function formaterDerniereConnexion(iso: string | null, maintenant: Date = new Date()): string {
  if (iso === null) return TEXTES_ETUDIANTS.jamaisConnecte;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return TEXTES_ETUDIANTS.jamaisConnecte;
  const jour = cleJour(date);
  if (jour === cleJour(maintenant)) return TEXTES_ETUDIANTS.aujourdhui(formaterHeure(date));
  if (jour === jourPrecedent(maintenant)) return TEXTES_ETUDIANTS.hier(formaterHeure(date));
  return formaterDate(iso);
}
