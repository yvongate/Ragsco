// Liste FERMÉE des variables publiques du frontend (story 8.7, AR-18 et AR-60, NFR-T1) : tout ce qui commence par `NEXT_PUBLIC_` est
// incorporé dans le code livré au navigateur. Un autre nom (clé de service, clé d'API de modèle, variable système de Vercel exposée
// par inadvertance...) fait échouer `next build` et `next dev` AVANT que quoi que ce soit soit publié. Aucune dépendance : ce fichier est
// lu par `next.config.ts` et par `tests/variables-publiques.test.mjs`.

export const VARIABLES_PUBLIQUES = Object.freeze([
  "NEXT_PUBLIC_SUPABASE_URL",
  "NEXT_PUBLIC_SUPABASE_ANON_KEY",
  "NEXT_PUBLIC_API_URL",
]);

/** Noms `NEXT_PUBLIC_*` de `env` qui ne sont pas dans la liste fermée (triés ; jamais de valeur). */
export function variablesPubliquesInterdites(env = process.env) {
  return Object.keys(env)
    .filter((nom) => nom.toUpperCase().startsWith("NEXT_PUBLIC_") && !VARIABLES_PUBLIQUES.includes(nom))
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
