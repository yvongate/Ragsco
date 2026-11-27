// Liste FERMÉE des variables publiques du frontend (story 8.7, AR-18 et AR-60, NFR-T1) : tout ce qui commence par `NEXT_PUBLIC_` est
// incorporé dans le code livré au navigateur. Un autre nom (clé de service, clé d'API de modèle, variable système de Vercel exposée
// par inadvertance...) fait échouer `next build` et `next dev` AVANT que quoi que ce soit soit publié. Aucune dépendance : ce fichier est
// lu par `next.config.ts` et par `tests/variables-publiques.test.mjs`.

export const VARIABLES_PUBLIQUES = Object.freeze([
  "NEXT_PUBLIC_SUPABASE_URL",
  "NEXT_PUBLIC_SUPABASE_ANON_KEY",
  "NEXT_PUBLIC_API_URL",
]);

// Variables posées par Vercel lui-même même quand « Automatically expose System Environment Variables » est désactivé (2026-11-27) :
// réglage de la plateforme, sans secret, et jamais lu par le code (Next.js n'incorpore au navigateur que les variables référencées).
// Liste exacte, nom par nom : tout autre `NEXT_PUBLIC_VERCEL_*` reste refusé.
export const VARIABLES_PLATEFORME_TOLEREES = Object.freeze(["NEXT_PUBLIC_VERCEL_OBSERVABILITY_CLIENT_CONFIG"]);

/** Noms `NEXT_PUBLIC_*` de `env` qui ne sont pas dans la liste fermée (triés ; jamais de valeur). */
export function variablesPubliquesInterdites(env = process.env) {
  return Object.keys(env)
    .filter(
      (nom) =>
        nom.toUpperCase().startsWith("NEXT_PUBLIC_") &&
        !VARIABLES_PUBLIQUES.includes(nom) &&
        !VARIABLES_PLATEFORME_TOLEREES.includes(nom),
    )
    .sort();
}

/** Lève une erreur nommant les variables interdites (jamais leur valeur). */
export function verifierVariablesPubliques(env = process.env) {
  const interdites = variablesPubliquesInterdites(env);
  if (interdites.length > 0) {
    throw new Error(
      `Variable(s) publique(s) non autorisée(s) : ${interdites.join(", ")}. Seules ${VARIABLES_PUBLIQUES.join(", ")} peuvent commencer par NEXT_PUBLIC_ ` +
        "(sur Vercel, désactivez « Automatically expose System Environment Variables »).",
    );
  }
}
