// Test des en-têtes de sécurité sur une réponse réelle de `next start` (build déjà fait).
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { createServer } from "node:net";
import { resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const racine = resolve(dirname(fileURLToPath(import.meta.url)), "..");
let serveur;
let base;

function portLibre() {
  return new Promise((ok, ko) => {
    const s = createServer();
    s.listen(0, () => {
      const { port } = s.address();
      s.close(() => ok(port));
    });
    s.on("error", ko);
  });
}

async function attendre(url) {
  for (let i = 0; i < 60; i++) {
    try {
      return await fetch(url);
    } catch {
      await new Promise((r) => setTimeout(r, 500));
    }
  }
  throw new Error("Le serveur next start n'a pas démarré.");
}

before(async () => {
  const port = await portLibre();
  base = `http://127.0.0.1:${port}`;
  serveur = spawn(process.execPath, [resolve(racine, "node_modules/next/dist/bin/next"), "start", "-p", String(port)], {
    cwd: racine,
    stdio: "ignore",
  });
  await attendre(base + "/");
});

after(() => {
  if (!serveur) return;
  if (process.platform === "win32") {
    spawnSync("taskkill", ["/pid", String(serveur.pid), "/T", "/F"], { stdio: "ignore" });
  } else {
    serveur.kill("SIGTERM");
  }
});

const directive = (csp, nom) => csp.split(";").map((d) => d.trim()).find((d) => d.startsWith(nom + " ")) ?? "";
const nonceDe = (csp) => /'nonce-([^']+)'/.exec(directive(csp, "script-src"))?.[1];

test("en-têtes de sécurité et nonce", async () => {
  const r = await fetch(base + "/");
  const csp = r.headers.get("content-security-policy") ?? "";
  const nonce = nonceDe(csp);
  assert.ok(nonce, "nonce absent de script-src");
  assert.ok(!directive(csp, "script-src").includes("'unsafe-inline'"));
  assert.ok(!directive(csp, "style-src").includes("'unsafe-inline'"));
  assert.ok(csp.includes("frame-ancestors 'none'"));
  assert.match(r.headers.get("strict-transport-security") ?? "", /max-age=\d+/);
  assert.equal(r.headers.get("x-content-type-options"), "nosniff");
  assert.ok(r.headers.get("referrer-policy"));

  const html = await r.text();
  const balises = html.match(/<script\b[^>]*>/g) ?? [];
  assert.ok(balises.length > 0);
  for (const b of balises) assert.ok(b.includes(`nonce="${nonce}"`), `nonce manquant : ${b}`);

  // Le script de mode d'affichage porte le nonce de la CSP de la même réponse.
  const scriptMode = html.match(/<script\b[^>]*>[^<]*classList[^<]*<\/script>/);
  assert.ok(scriptMode, "script de mode d'affichage absent du HTML");
  assert.equal(/nonce="([^"]+)"/.exec(scriptMode[0])?.[1], nonce);

  const r2 = await fetch(base + "/");
  assert.notEqual(nonceDe(r2.headers.get("content-security-policy") ?? ""), nonce);
});

test("le bandeau de réveil est monté dans le layout (région role=status)", async () => {
  const html = await (await fetch(base + "/")).text();
  assert.match(html, /role="status"/);
});
