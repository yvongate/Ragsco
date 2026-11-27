import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { estCodeConnu } from "@/lib/messages";
import { CODES_ERREUR_FLUX, interpreterEvenement } from "./evenements";
import { lireEvenements } from "./lecteur";

// Test de contrat (story 3.5) : le fichier de schéma exporté par le backend (story 3.2) est la source de
// vérité. Un exemple valide de chaque événement est (1) validé contre ce schéma et (2) lu avec succès par le
// lecteur de flux. Aucune bibliothèque de validation n'est installée : validateur minimal du sous-ensemble
// de JSON Schema utilisé par le fichier (type, enum, required, additionalProperties, anyOf, items, $ref, uuid).

type Schema = {
  $ref?: string;
  type?: string;
  enum?: unknown[];
  format?: string;
  required?: string[];
  properties?: Record<string, Schema>;
  additionalProperties?: boolean;
  anyOf?: Schema[];
  items?: Schema;
};
type Racine = {
  $defs: Record<string, Schema>;
  evenements: Record<string, Schema>;
  "x-version-contrat": string;
};

const racine = JSON.parse(
  readFileSync(resolve(process.cwd(), "../backend/contrats/evenements-sse.schema.json"), "utf-8"),
) as Racine;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function valider(valeur: unknown, schema: Schema, chemin = "$"): string[] {
  if (schema.$ref) {
    const nom = schema.$ref.replace("#/$defs/", "");
    return valider(valeur, racine.$defs[nom], chemin);
  }
  if (schema.anyOf) {
    const essais = schema.anyOf.map((s) => valider(valeur, s, chemin));
    return essais.some((e) => e.length === 0) ? [] : [`${chemin} : aucune alternative ne convient`];
  }
  const erreurs: string[] = [];
  if (schema.enum && !schema.enum.includes(valeur)) erreurs.push(`${chemin} : hors énumération`);
  switch (schema.type) {
    case "string":
      if (typeof valeur !== "string") return [`${chemin} : chaîne attendue`];
      if (schema.format === "uuid" && !UUID.test(valeur)) erreurs.push(`${chemin} : uuid attendu`);
      break;
    case "integer":
      if (typeof valeur !== "number" || !Number.isInteger(valeur)) return [`${chemin} : entier attendu`];
      break;
    case "boolean":
      if (typeof valeur !== "boolean") return [`${chemin} : booléen attendu`];
      break;
    case "null":
      if (valeur !== null) return [`${chemin} : null attendu`];
      break;
    case "array":
      if (!Array.isArray(valeur)) return [`${chemin} : tableau attendu`];
      if (schema.items) valeur.forEach((v, i) => erreurs.push(...valider(v, schema.items as Schema, `${chemin}[${i}]`)));
      break;
    case "object": {
      if (typeof valeur !== "object" || valeur === null || Array.isArray(valeur)) return [`${chemin} : objet attendu`];
      const o = valeur as Record<string, unknown>;
      for (const requis of schema.required ?? []) if (!(requis in o)) erreurs.push(`${chemin}.${requis} : manquant`);
      for (const [k, v] of Object.entries(o)) {
        const sous = schema.properties?.[k];
        if (sous) erreurs.push(...valider(v, sous, `${chemin}.${k}`));
        else if (schema.additionalProperties === false) erreurs.push(`${chemin}.${k} : propriété inconnue`);
      }
      break;
    }
  }
  return erreurs;
}

const ID = "00000000-0000-4000-8000-000000000001";
const SOURCE = {
  id: ID,
  ordre: 1,
  type: "cours",
  titre: "Réseaux — chapitre 2",
  matiere: "Réseaux",
  page_ou_section: "p. 12",
  extrait: "Le protocole TCP est orienté connexion.",
  partiel: false,
  image_disponible: true,
  etat: "disponible",
};

// Un exemple valide par événement (le nom est celui de la ligne `event:`).
const EXEMPLES: Record<string, unknown> = {
  etape: { etape: "recherche", nb_documents: 4 },
  jeton: { texte: "Le protocole TCP " },
  sources: { message_id: ID, cours: [SOURCE], web: [] },
  retrait: { message_id: ID, motif: "sources_insuffisantes" },
  fin: { message_id: ID, statut: "ok", decision: null, issue: "AUCUNE_SOURCE_FIABLE", web_non_consulte: false, sujet_sensible: false },
  erreur: { type: "panne", code: "FOURNISSEUR_IA_INDISPONIBLE" },
};

// Lecture complète attendue pour chaque exemple (champs du contrat, `decision` nulle comprise).
const ATTENDUS: Record<string, unknown> = {
  etape: { nom: "etape", etape: "recherche", decision: null, nbDocuments: 4, nbPassages: null },
  jeton: { nom: "jeton", texte: "Le protocole TCP " },
  sources: { nom: "sources", messageId: ID, cours: [SOURCE], web: [] },
  retrait: { nom: "retrait", messageId: ID, motif: "sources_insuffisantes" },
  fin: { nom: "fin", messageId: ID, statut: "ok", decision: null, issue: "AUCUNE_SOURCE_FIABLE", webNonConsulte: false, sujetSensible: false },
  erreur: { nom: "erreur", type: "panne", code: "FOURNISSEUR_IA_INDISPONIBLE", retryAfter: null },
};

describe("contrat des événements SSE (backend/contrats/evenements-sse.schema.json)", () => {
  it("le schéma décrit exactement les six événements de l'AD-29 (version 1)", () => {
    expect(Object.keys(racine.evenements).sort()).toEqual(["erreur", "etape", "fin", "jeton", "retrait", "sources"]);
    expect(racine["x-version-contrat"]).toBe("1");
    expect(Object.keys(EXEMPLES).sort()).toEqual(Object.keys(racine.evenements).sort());
  });

  it.each(Object.keys(EXEMPLES))("exemple « %s » : valide pour le schéma ET lu par le lecteur", async (nom) => {
    expect(valider(EXEMPLES[nom], racine.evenements[nom])).toEqual([]);
    const octets = new TextEncoder().encode(`event: ${nom}\ndata: ${JSON.stringify(EXEMPLES[nom])}\n\n`);
    const flux = new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(octets);
        c.close();
      },
    });
    const lus = [];
    for await (const e of lireEvenements(flux)) lus.push(e);
    expect(lus).toHaveLength(1);
    expect(lus[0]).toEqual(ATTENDUS[nom]);
  });

  it("le validateur détecte un écart (propriété inconnue, champ manquant, valeur hors énumération)", () => {
    expect(valider({ texte: "a", en_trop: 1 }, racine.evenements.jeton)).not.toEqual([]);
    expect(valider({ message_id: ID }, racine.evenements.fin)).not.toEqual([]);
    expect(valider({ type: "autre", code: "ERREUR_INTERNE" }, racine.evenements.erreur)).not.toEqual([]);
    expect(valider({ ...EXEMPLES.fin as object, message_id: "x" }, racine.evenements.fin)).not.toEqual([]);
  });

  it("variantes du contrat : etape complète, erreur de refus, fin ok avec decision, sujet sensible", async () => {
    const variantes: [string, unknown][] = [
      ["etape", { etape: "generation", decision: "cours" }],
      ["etape", { etape: "notation", nb_passages: 5 }],
      ["erreur", { type: "refus", code: "REFUS_GARDE_FOU", retry_after: null }],
      ["erreur", { type: "panne", code: "SESSION_SUPPRIMEE" }],
      ["fin", { message_id: ID, statut: "ok", decision: "cours", issue: "ok", web_non_consulte: false, sujet_sensible: true }],
    ];
    for (const [nom, donnees] of variantes) {
      expect(valider(donnees, racine.evenements[nom])).toEqual([]);
    }
  });
});

// Story 3.13b : `erreur` et ses codes correspondent EXACTEMENT au fichier de schéma du backend.
describe("contrat de l'événement erreur (story 3.13b)", () => {
  const erreur = racine.$defs.ErreurEvenement;

  it("les codes connus du client sont ceux de l'énumération du schéma, ni plus ni moins", () => {
    const codesSchema = (erreur.properties?.code.enum ?? []) as string[];
    expect([...CODES_ERREUR_FLUX].sort()).toEqual([...codesSchema].sort());
  });

  it("les types sont panne et refus, les champs exacts, et chaque code a son texte dans lib/messages", () => {
    expect([...(erreur.properties?.type.enum ?? [])].sort()).toEqual(["panne", "refus"]);
    expect(Object.keys(erreur.properties ?? {}).sort()).toEqual(["code", "retry_after", "type"]);
    expect(erreur.required).toEqual(["type", "code"]);
    expect(erreur.additionalProperties).toBe(false);
    for (const code of CODES_ERREUR_FLUX) expect(estCodeConnu(code), code).toBe(true);
  });

  it("chaque code du schéma est valide au schéma ET lu par le client (type panne ou refus)", () => {
    for (const code of CODES_ERREUR_FLUX) {
      const charge = { type: "panne", code };
      expect(valider(charge, racine.evenements.erreur)).toEqual([]);
      expect(interpreterEvenement("erreur", charge)).toEqual({ nom: "erreur", type: "panne", code, retryAfter: null });
    }
    expect(interpreterEvenement("erreur", { type: "refus", code: "RATE_LIMITED", retry_after: 12 })).toEqual({
      nom: "erreur",
      type: "refus",
      code: "RATE_LIMITED",
      retryAfter: 12,
    });
  });

  it("les codes de la story 3.13 figurent au schéma (COMPTE_DESACTIVE, SESSION_SUPPRIMEE, CONNEXION_EXPIREE, pannes)", () => {
    for (const code of ["COMPTE_DESACTIVE", "SESSION_SUPPRIMEE", "CONNEXION_EXPIREE", "FOURNISSEUR_IA_INDISPONIBLE", "RECHERCHE_INDISPONIBLE"]) {
      expect(erreur.properties?.code.enum).toContain(code);
    }
  });
});
