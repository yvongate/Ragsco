import { defineConfig } from "vitest/config";
import { fileURLToPath } from "node:url";

// Tests unitaires du client d'API et du bandeau (jsdom, horloge simulée).
export default defineConfig({
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  oxc: { jsx: { runtime: "automatic" } },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    restoreMocks: true,
    env: {
      NEXT_PUBLIC_API_URL: "http://api.test",
      // Valeurs factices : le client Supabase est simulé dans les tests.
      NEXT_PUBLIC_SUPABASE_URL: "http://supabase.test",
      NEXT_PUBLIC_SUPABASE_ANON_KEY: "cle-anon-factice",
    },
  },
});
