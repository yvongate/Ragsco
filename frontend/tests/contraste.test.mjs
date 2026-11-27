// Test de contraste WCAG 2.1 : lit les valeurs dans src/app/globals.css (ou dans le fichier
// indiqué par CONTRASTE_CSS) et vérifie les paires de la table de contrastes de DESIGN.md
// dans les modes clair et sombre. Aucune dépendance.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const chemin =
  process.env.CONTRASTE_CSS ?? fileURLToPath(new URL("../src/app/globals.css", import.meta.url));
const css = readFileSync(chemin, "utf8");

// Valeurs hexadécimales déclarées (`--nom: #rrggbb;`), tous jeux confondus.
const valeurs = {};
for (const m of css.matchAll(/--([a-z-]+):\s*(#[0-9a-fA-F]{6,8})\s*;/g)) {
  valeurs[m[1]] = m[2];
}

function couleur(nom, mode) {
  const cle = mode === "sombre" ? `${nom}-dark` : nom;
  const hex = valeurs[cle];
  assert.ok(hex, `variable --${cle} introuvable dans ${chemin}`);
  assert.ok(hex.length === 7, `--${cle} : couleur avec transparence non comparable (${hex})`);
  return [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
}

function luminance([r, g, b]) {
  const [R, G, B] = [r, g, b].map((v) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * R + 0.7152 * G + 0.0722 * B;
}

function contraste(a, b) {
  const [l1, l2] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (l1 + 0.05) / (l2 + 0.05);
}

// [premier plan, arrière-plan, nature] : "texte" >= 4,5 ; "contour" >= 3.
const paires = [
  ["ink", "bg", "texte"],
  ["ink", "sidebar", "texte"],
  ["ink", "surface", "texte"],
  ["ink", "surface-raised", "texte"],
  ["ink-muted", "bg", "texte"],
  ["ink-muted", "sidebar", "texte"],
  ["ink-muted", "surface", "texte"],
  ["ink-muted", "surface-raised", "texte"],
  ["accent-ink", "accent-soft", "texte"],
  ["accent-ink", "bg", "texte"],
  ["accent-ink", "surface", "texte"],
  ["ink", "accent-soft", "texte"],
  ["on-accent", "accent", "texte"],
  ["on-accent", "accent-hover", "texte"],
  ["success", "surface", "texte"],
  ["success", "bg", "texte"],
  ["warning", "surface", "texte"],
  ["warning", "bg", "texte"],
  ["danger", "surface", "texte"],
  ["danger", "bg", "texte"],
  ["on-danger", "danger", "texte"],
  ["border-strong", "bg", "contour"],
  ["border-strong", "surface", "contour"],
  ["border-strong", "surface-raised", "contour"],
  ["accent-vis", "bg", "contour"],
  ["accent-vis", "sidebar", "contour"],
  ["accent-vis", "surface", "contour"],
  ["accent-vis", "surface-raised", "contour"],
  ["accent-vis", "accent-soft", "contour"],
  // Zone de dépôt (story 2.9) : cadre pointillé au survol d'un fichier, texte « Déposez vos fichiers ici ».
  ["border-strong", "accent-soft", "contour"],
  // Compositeur (story 3.3) : compteur de longueur et message de limite en couleur d'avertissement.
  ["warning", "surface-raised", "texte"],
  // Citations, chips de sources et panneau d'extrait (story 3.9) : pastille et chip (accent-ink sur accent-soft,
  // « p. 12 »), citation active (on-accent sur accent), panneau (surface-raised), extrait surligné et souligné.
  ["accent-ink", "surface-raised", "texte"],
  ["ink-muted", "accent-soft", "texte"],
  ["ink", "surface-raised", "texte"],
  ["border-strong", "accent-soft", "contour"],
  ["accent-vis", "surface-raised", "contour"],
  ["accent-vis", "accent-soft", "contour"],
  // Bandeau de garde-fou (story 5.3, `banner-guardrail`) : fond neutre `warning-soft`, texte `ink` et `ink-muted`, icône
  // `shield-alert` / `clock` teintée `warning` (non textuelle : 3:1), texte du bouton « Reformuler » sur `accent` (déjà couvert).
  // Story 5.8 : la variante `retrait` du même bandeau (Réponse retirée) réutilise exactement ces paires, aucune couleur nouvelle.
  ["ink", "warning-soft", "texte"],
  ["ink-muted", "warning-soft", "texte"],
  ["warning", "warning-soft", "texte"],
  ["warning", "warning-soft", "contour"],
  // Tableau de bord et page Statistiques (stories 6.4 et 6.6) : aucune couleur nouvelle. Tuiles `stat-tile` sur `surface` (ink,
  // ink-muted, danger, accent-ink : paires ci-dessus) ; graphiques sur `surface-raised` : courbe, marqueurs et barres en `accent-vis`
  // (contour 3:1), étiquettes en `ink` et `ink-muted` ; bouton radio actif : `ink` sur `accent-soft` et contour `accent-vis`. La grille
  // `border` est décorative (chaque valeur est étiquetée) : aucun seuil de contraste ne lui est appliqué.
  ["danger", "surface-raised", "texte"],
];

for (const mode of ["clair", "sombre"]) {
  for (const [fg, fond, nature] of paires) {
    const seuil = nature === "texte" ? 4.5 : 3;
    test(`${mode} : ${fg} / ${fond} >= ${seuil}:1`, () => {
      const ratio = contraste(couleur(fg, mode), couleur(fond, mode));
      assert.ok(
        ratio >= seuil,
        `mode ${mode}, paire ${fg} / ${fond} : ${ratio.toFixed(2)}:1 < ${seuil}:1`,
      );
    });
  }
}

test("valeurs de référence de DESIGN.md (tolérance 0,05)", () => {
  for (const mode of ["clair", "sombre"]) {
    const a = contraste(couleur("on-accent", mode), couleur("accent", mode));
    assert.ok(Math.abs(a - 6.29) <= 0.05, `mode ${mode}, on-accent / accent : ${a.toFixed(2)} (attendu 6,29)`);
  }
  const clair = contraste(couleur("ink-muted", "clair"), couleur("surface", "clair"));
  assert.ok(Math.abs(clair - 7.17) <= 0.05, `mode clair, ink-muted / surface : ${clair.toFixed(2)} (attendu 7,17)`);
});

// Branchement du mode sombre : chaque `--x-dark` déclaré dans :root est repris par `--x` dans `.dark`.
function bloc(selecteur) {
  const debut = css.indexOf(`\n${selecteur} {`);
  assert.ok(debut >= 0, `bloc ${selecteur} introuvable`);
  return css.slice(debut, css.indexOf("\n}", debut));
}

test("chaque --x-dark a sa ligne `--x: var(--x-dark)` dans .dark", () => {
  const sombre = bloc(".dark");
  const manquants = Object.keys(valeurs)
    .filter((nom) => nom.endsWith("-dark"))
    .map((nom) => nom.slice(0, -5))
    .filter((base) => !new RegExp(String.raw`--${base}:\s*var\(--${base}-dark\)\s*;`).test(sombre));
  assert.deepEqual(manquants, [], `non branchés dans .dark : ${manquants.join(", ")}`);
});

// Tokens Tailwind utilisés par le bouton : ils doivent exister dans `@theme inline`.
test("les tokens utilisés par button.tsx existent dans @theme inline", () => {
  const theme = bloc("@theme inline");
  const bouton = readFileSync(
    fileURLToPath(new URL("../src/components/ui/button.tsx", import.meta.url)),
    "utf8",
  );
  const couleurs = new Set();
  for (const m of bouton.matchAll(/(?:^|[\s"'`:])(?:bg|text|border|outline)-([a-z]+(?:-[a-z]+)*)(?=[\s"'`/]|$)/g)) {
    if (!["transparent", "none", "sm", "md", "lg", "offset"].includes(m[1])) couleurs.add(m[1]);
  }
  for (const attendu of ["accent", "on-accent", "accent-hover", "border-strong", "surface-raised", "danger", "on-danger", "focus-ring", "ink", "surface"]) {
    assert.ok(couleurs.has(attendu), `button.tsx n'utilise plus ${attendu} (liste du test à mettre à jour)`);
  }
  for (const nom of couleurs) {
    assert.ok(theme.includes(`--color-${nom}:`), `token --color-${nom} absent de @theme inline`);
  }
  for (const nom of ["spacing-touch", "radius-md"]) {
    assert.ok(theme.includes(`--${nom}:`), `token --${nom} absent de @theme inline`);
  }
});
