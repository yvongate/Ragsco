import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

// Test de contrat (story 3.8) : le type TypeScript `SourceCitee` généré depuis l'OpenAPI (schema.ts) a exactement les
// champs du schéma OpenAPI du backend (modèle Pydantic unique `SourceCitee`) et du contrat SSE (événement `sources`).
// Le même contrôle côté Pydantic est dans `backend/tests/test_citations.py`.

const racineDepot = resolve(process.cwd(), "..");
const schemaTs = readFileSync(resolve(racineDepot, "frontend/src/lib/api/schema.ts"), "utf-8");
const openapi = JSON.parse(readFileSync(resolve(racineDepot, "backend/docs/api/openapi.json"), "utf-8")) as {
  components: { schemas: Record<string, { properties: Record<string, unknown> }> };
};
const contratSse = JSON.parse(
  readFileSync(resolve(racineDepot, "backend/contrats/evenements-sse.schema.json"), "utf-8"),
) as { $defs: Record<string, { properties: Record<string, unknown> }> };

/** Propriétés de premier niveau de `Nom: { … };` dans `components.schemas` du fichier généré. */
function champsTs(nom: string): string[] {
  const debut = schemaTs.indexOf(`        ${nom}: {`);
  expect(debut).toBeGreaterThan(-1);
  const fin = schemaTs.indexOf("\n        };", debut);
  const bloc = schemaTs.slice(debut, fin);
  return [...bloc.matchAll(/^ {12}([a-z_]+)\??: /gm)].map((m) => m[1]).sort();
}

describe("contrat SourceCitee : Pydantic, OpenAPI, SSE et types TypeScript générés", () => {
  const attendus = Object.keys(openapi.components.schemas.SourceCitee.properties).sort();

  it("le type généré a les champs du schéma OpenAPI", () => {
    expect(champsTs("SourceCitee")).toEqual(attendus);
    expect(attendus).toEqual(
      [
        "id", "ordre", "type", "titre", "page_ou_section", "extrait", "partiel", "matiere", "etat",
        "image_disponible", "description_page", "url", "domaine", "extrait_web",
      ].sort(),
    );
  });

  it("l'événement SSE `sources` partage la même définition que GET …/messages", () => {
    expect(Object.keys(contratSse.$defs.SourceCitee.properties).sort()).toEqual(attendus);
    expect(champsTs("MessageReponse")).toContain("sources");
    expect(schemaTs).toContain('sources?: components["schemas"]["SourceCitee"][];');
  });

  it("aucune définition TypeScript parallèle n'existe dans schema.ts", () => {
    expect(schemaTs.match(/^ {8}SourceCitee: \{/gm)).toHaveLength(1);
  });

  // Story 3.10 : `description_page` (400 caractères au plus) et la route d'image d'une Source citée.
  it("description_page est bornée à 400 caractères dans l'OpenAPI et le contrat SSE", () => {
    const maxLength = (propriete: unknown): (number | undefined)[] => {
      const p = propriete as { maxLength?: number; anyOf?: { maxLength?: number }[] };
      return (p.anyOf ?? [p]).map((v) => v.maxLength);
    };
    expect(maxLength(openapi.components.schemas.SourceCitee.properties.description_page)).toContain(400);
    expect(maxLength(contratSse.$defs.SourceCitee.properties.description_page)).toContain(400);
    expect(schemaTs).toMatch(/description_page\?: string \| null;/);
    expect(schemaTs).toMatch(/image_disponible: boolean;/);
  });

  // Story 3.11 : complément web. `web_non_consulte` sur le message assistant (GET) et sur `fin`, `source: "web"` sur
  // l'étape `recherche`, Sources web séparées dans `sources.web` ; titre, url, domaine, extrait_web figés par le backend.
  it("le complément web est exposé : web_non_consulte, étape recherche source web, sources.web", () => {
    expect(champsTs("MessageReponse")).toContain("web_non_consulte");
    expect(Object.keys(openapi.components.schemas.MessageReponse.properties)).toContain("web_non_consulte");
    expect(Object.keys(contratSse.$defs.FinEvenement.properties)).toContain("web_non_consulte");
    expect(Object.keys(contratSse.$defs.EtapeEvenement.properties)).toContain("source");
    expect(JSON.stringify(contratSse.$defs.EtapeEvenement.properties.source)).toContain('"web"');
    expect(Object.keys(contratSse.$defs.SourcesEvenement.properties).sort()).toEqual(["cours", "message_id", "web"]);
    for (const champ of ["titre", "url", "domaine", "extrait_web"]) {
      expect(Object.keys(contratSse.$defs.SourceCitee.properties)).toContain(champ);
    }
    expect(JSON.stringify(contratSse.$defs.SourceCitee.properties.type)).toContain('"web"');
    const maxLength = (propriete: unknown): (number | undefined)[] => {
      const p = propriete as { maxLength?: number; anyOf?: { maxLength?: number }[] };
      return (p.anyOf ?? [p]).map((v) => v.maxLength);
    };
    expect(maxLength(openapi.components.schemas.SourceCitee.properties.extrait_web)).toContain(400);
  });

  it("la seule route d'image est celle d'une Source citée, sans numéro de page libre", () => {
    const chemins = Object.keys(
      (JSON.parse(readFileSync(resolve(racineDepot, "backend/docs/api/openapi.json"), "utf-8")) as { paths: object }).paths,
    );
    const route = "/api/v1/sessions/{session_id}/sources/{source_id}/image";
    expect(chemins.filter((c) => /image|page/i.test(c))).toEqual([route]);
    expect(schemaTs).toContain(`"${route}": {`);
    const debut = schemaTs.indexOf("lire_image_source_api_v1_sessions__session_id__sources__source_id__image_get: {");
    const bloc = schemaTs.slice(debut, schemaTs.indexOf("\n    };", debut));
    expect(bloc).toContain("session_id: string;");
    expect(bloc).toContain("source_id: string;");
    const parametres = bloc.slice(0, bloc.indexOf("requestBody"));
    expect(parametres).not.toMatch(/page|query\?: \{/);
    expect(bloc).toContain('"image/webp": unknown;');
  });
});
