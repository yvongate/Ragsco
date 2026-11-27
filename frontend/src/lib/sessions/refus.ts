// Refus d'une question avant le flux (422, rien d'enregistré) : garde-fou (story 5.3) ou question hors cadre (2026-11-22).
// Même traitement à l'écran (la bulle reste, bandeau « Reformuler », jamais « Renvoyer ») ; seul le texte du bandeau diffère.
export const CODES_REFUS: ReadonlySet<string> = new Set(["REFUS_GARDE_FOU", "HORS_CADRE"]);

export function estRefus(code: string | null | undefined): boolean {
  return code != null && CODES_REFUS.has(code);
}
