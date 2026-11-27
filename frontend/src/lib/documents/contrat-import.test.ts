import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, expectTypeOf, it } from "vitest";
import type { components, operations } from "@/lib/api/schema";
import { MESSAGES_IMPORT } from "@/lib/messages";
import { codeDepuisStatut, type DocumentListe } from "./api";

// Contrat de l'import (stories 2.1, 2.9) : les types de la réponse `201` et les statuts d'erreur viennent
// de `schema.ts`, généré depuis l'OpenAPI du backend (`npm run gen:api`) ; rien n'est réécrit à la main.
type Import = operations["importer_document_api_v1_admin_documents_post"];

describe("contrat d'import avec le schéma généré", () => {
  it("la réponse 201 est le type généré DocumentReponse", () => {
    expectTypeOf<DocumentListe>().toEqualTypeOf<components["schemas"]["DocumentReponse"]>();
    expectTypeOf<Import["responses"][201]["content"]["application/json"]>().toEqualTypeOf<DocumentListe>();
  });

  it("les statuts d'erreur gérés sont exactement ceux de la route générée", () => {
    type Statuts = keyof Import["responses"];
    expectTypeOf<Statuts>().toEqualTypeOf<201 | 401 | 403 | 409 | 413 | 415 | 422 | 503>();
  });

  it("chaque statut d'erreur documenté donne un code décrit par l'OpenAPI, avec un message pour les refus d'import", () => {
    const source = readFileSync(resolve(process.cwd(), "src/lib/api/schema.ts"), "utf8");
    const debut = source.indexOf("importer_document_api_v1_admin_documents_post: {");
    const fin = source.indexOf("relancer_indexation_api_v1_admin_documents__document_id__indexation_post: {");
    const operation = source.slice(debut, fin);
    for (const [statut, code] of [
      [401, "CONNEXION_EXPIREE"],
      [409, "DOUBLON"],
      [413, "FICHIER_TROP_VOLUMINEUX"],
      [415, "FORMAT_NON_PRIS_EN_CHARGE"],
      [422, "FICHIER_REFUSE"],
      [503, "SERVICE_INDISPONIBLE"],
    ] as const) {
      expect(operation).toMatch(new RegExp(String.raw`@description ${code}[^\n]*\*/\s*${statut}: \{`));
      expect(codeDepuisStatut(statut)).toBe(code);
    }
    for (const code of ["DOUBLON", "FICHIER_TROP_VOLUMINEUX", "FORMAT_NON_PRIS_EN_CHARGE", "FICHIER_REFUSE"]) {
      expect(Object.keys(MESSAGES_IMPORT)).toContain(code);
    }
  });
});
