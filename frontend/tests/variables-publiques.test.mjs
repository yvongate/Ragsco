// Story 8.7 : liste fermée des variables NEXT_PUBLIC_* (le build échoue sur un autre nom) et construction de la CSP de production.
// Lancé par `npm run test:variables` (node --test, aucune dépendance, aucun build, aucun réseau).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import {
  VARIABLES_PUBLIQUES,
  variablesPubliquesInterdites,
  verifierVariablesPubliques,
} from "../config/variables-publiques.mjs";
import { construireCsp, origineDe } from "../config/csp.mjs";

const lire = (chemin) => readFileSync(fileURLToPath(new URL(chemin, import.meta.url)), "utf8");

test("la liste fermée contient exactement les trois variables publiques", () => {
  assert.deepEqual([...VARIABLES_PUBLIQUES].sort(), [
    "NEXT_PUBLIC_API_URL",
    "NEXT_PUBLIC_SUPABASE_ANON_KEY",
    "NEXT_PUBLIC_SUPABASE_URL",
  ]);
});

test("les trois variables autorisées passent, les variables sans préfixe aussi", () => {
  const env = {
    NEXT_PUBLIC_SUPABASE_URL: "https://x.supabase.co",
    NEXT_PUBLIC_SUPABASE_ANON_KEY: "anon",
    NEXT_PUBLIC_API_URL: "https://api.test",
    SUPABASE_SERVICE_KEY: "ne-concerne-pas-le-navigateur",
  };
  assert.deepEqual(variablesPubliquesInterdites(env), []);
  assert.doesNotThrow(() => verifierVariablesPubliques(env));
});

test("un autre nom NEXT_PUBLIC_* fait échouer la construction, sans jamais citer la valeur", () => {
  const env = { NEXT_PUBLIC_API_URL: "https://api.test", NEXT_PUBLIC_OPENAI_API_KEY: "sk-valeur-secrete", NEXT_PUBLIC_VERCEL_URL: "x.vercel.app" };
  assert.deepEqual(variablesPubliquesInterdites(env), ["NEXT_PUBLIC_OPENAI_API_KEY", "NEXT_PUBLIC_VERCEL_URL"]);
  assert.throws(() => verifierVariablesPubliques(env), (erreur) => {
    assert.match(erreur.message, /NEXT_PUBLIC_OPENAI_API_KEY/);
    assert.match(erreur.message, /NEXT_PUBLIC_VERCEL_URL/);
    assert.doesNotMatch(erreur.message, /sk-valeur-secrete/);
    return true;
  });
});

test("seule la variable de plateforme tolérée de Vercel passe, nom exact ; les autres NEXT_PUBLIC_VERCEL_* restent refusées", () => {
  const env = {
    NEXT_PUBLIC_API_URL: "https://api.test",
    NEXT_PUBLIC_VERCEL_OBSERVABILITY_CLIENT_CONFIG: "{}",
    NEXT_PUBLIC_VERCEL_ENV: "production",
    next_public_vercel_observability_client_config: "{}",
  };
  assert.deepEqual(variablesPubliquesInterdites(env), ["NEXT_PUBLIC_VERCEL_ENV", "next_public_vercel_observability_client_config"]);
});

test("la casse ne contourne pas la liste", () => {
  assert.deepEqual(variablesPubliquesInterdites({ next_public_cle: "x" }), ["next_public_cle"]);
});

test("next.config.ts appelle la vérification au chargement", () => {
  const config = lire("../next.config.ts");
  assert.match(config, /from "\.\/config\/variables-publiques\.mjs"/);
  assert.match(config, /verifierVariablesPubliques\(\)/);
});

test("CSP de production : connect-src = 'self', l'API et Supabase, rien d'autre", () => {
  const csp = construireCsp({ nonce: "abc", supabaseUrl: "https://projet.supabase.co", apiUrl: "https://api.onrender.com/" });
  assert.match(csp, /connect-src 'self' https:\/\/projet\.supabase\.co https:\/\/api\.onrender\.com(;|$)/);
  assert.doesNotMatch(csp, /ws:|localhost|unsafe-eval|unsafe-inline|\*/);
  assert.match(csp, /upgrade-insecure-requests/);
  assert.match(csp, /script-src 'self' 'nonce-abc' 'strict-dynamic'/);
});

test("CSP : adresse absente ou invalide = aucune origine ajoutée, doublon ignoré", () => {
  assert.match(construireCsp({ nonce: "n", supabaseUrl: "", apiUrl: "pas une adresse" }), /connect-src 'self'(;|$)/);
  assert.match(construireCsp({ nonce: "n", supabaseUrl: "https://a.test", apiUrl: "https://a.test/v1" }), /connect-src 'self' https:\/\/a\.test(;|$)/);
  assert.equal(origineDe("https://a.test:8443/chemin?x=1"), "https://a.test:8443");
});

test("CSP de développement : ouvre ws: et localhost seulement hors production", () => {
  assert.match(construireCsp({ nonce: "n", dev: true, supabaseUrl: "http://s.test", apiUrl: "http://localhost:8000" }), /ws: http:\/\/localhost:\*/);
});

test("proxy.ts construit la CSP avec les deux variables publiques et sans autre source", () => {
  const proxy = lire("../src/proxy.ts");
  assert.match(proxy, /construireCsp\(/);
  assert.match(proxy, /process\.env\.NEXT_PUBLIC_SUPABASE_URL/);
  assert.match(proxy, /process\.env\.NEXT_PUBLIC_API_URL/);
});
