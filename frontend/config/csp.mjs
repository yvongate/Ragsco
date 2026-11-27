// Construction de la Content-Security-Policy (story 8.7, AR-16) : isolée de `src/proxy.ts` pour être testée sans Next.js.
// `connect-src` = « 'self' », l'ORIGINE de l'API et l'ORIGINE de Supabase, rien d'autre en production (aucun joker, aucun schéma seul).

/** Origine (schéma, hôte, port) d'une adresse ; chaîne vide si l'adresse est absente ou invalide (elle n'est alors pas autorisée). */
export function origineDe(url) {
  if (!url) return "";
  try {
    return new URL(url).origin;
  } catch {
    return "";
  }
}

export function construireCsp({ nonce, dev = false, supabaseUrl, apiUrl }) {
  const connexions = ["'self'"];
  for (const url of [supabaseUrl, apiUrl]) {
    const origine = origineDe(url);
    if (origine && origine !== "null" && !connexions.includes(origine)) connexions.push(origine);
  }
  if (dev) connexions.push("ws:", "http://localhost:*");

  return [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${dev ? " 'unsafe-eval'" : ""}`,
    // Next.js et les styles de composants posent le nonce ; aucun 'unsafe-inline' en production.
    `style-src 'self' 'nonce-${nonce}'${dev ? " 'unsafe-inline'" : ""}`,
    "img-src 'self' data: blob:",
    "font-src 'self'",
    `connect-src ${connexions.join(" ")}`,
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    ...(dev ? [] : ["upgrade-insecure-requests"]),
  ].join("; ");
}
