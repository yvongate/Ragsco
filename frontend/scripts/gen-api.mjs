// Génère src/lib/api/schema.ts depuis le schéma OpenAPI du backend.
// 1. Export du schéma dans le conteneur backend (valeurs factices : aucun .env réel requis).
// 2. openapi-typescript écrit les types ; ce fichier est généré, jamais modifié à la main.
import { spawnSync } from "node:child_process";
import { readFileSync, writeFileSync, mkdirSync, existsSync, rmSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const racine = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const frontend = resolve(racine, "frontend");
const schemaJson = resolve(racine, "backend", "docs", "api", "openapi.json");
const sortie = resolve(frontend, "src", "lib", "api", "schema.ts");
const shell = process.platform === "win32";

function lancer(commande, args, options = {}) {
  return spawnSync(commande, args, { stdio: "inherit", shell, ...options });
}

const docker = spawnSync("docker", ["info"], { stdio: "ignore", shell });
if (docker.status !== 0) {
  console.error(
    "Docker est indisponible : démarrez Docker puis relancez `npm run gen:api` " +
      "(l'export du schéma OpenAPI s'exécute dans le conteneur backend).",
  );
  process.exit(1);
}

// Supprime un export périmé : jamais de types générés depuis un ancien schéma.
rmSync(schemaJson, { force: true });

// Valeurs factices passées au conteneur : l'export n'ouvre aucune connexion.
const exportSchema = lancer(
  "docker",
  [
    "compose", "run", "--rm", "--no-deps",
    "-e", "ENV=test",
    "-e", "DATABASE_URL=postgresql://export@localhost/export",
    "-e", "SUPABASE_URL=http://localhost:54321",
    "-e", "SUPABASE_SERVICE_KEY=export",
    "-e", "CORS_ORIGINS=http://localhost:3000",
    "-e", "ADMIN_EMAIL=export@example.com",
    "backend", "python", "-m", "app.exporter_openapi", "--ecrire",
  ],
  { cwd: racine },
);
if (exportSchema.status !== 0 || !existsSync(schemaJson)) {
  console.error("L'export du schéma OpenAPI a échoué.");
  process.exit(exportSchema.status || 1);
}

mkdirSync(dirname(sortie), { recursive: true });
const types = lancer("npx", ["--no-install", "openapi-typescript", schemaJson, "-o", sortie], {
  cwd: frontend,
});
if (types.status !== 0) {
  console.error("La génération des types a échoué.");
  process.exit(types.status || 1);
}

const entete =
  "/* FICHIER GÉNÉRÉ par `npm run gen:api` depuis l'OpenAPI du backend.\n" +
  " * Ne jamais le modifier à la main : relancer la commande. */\n\n";
writeFileSync(sortie, entete + readFileSync(sortie, "utf-8"));
console.log(`Types écrits dans ${sortie}`);
