import { beforeEach, describe, expect, it, vi } from "vitest";

const appelerApi = vi.fn();
vi.mock("@/lib/auth/session", () => ({ appelerApi: (...a: unknown[]) => appelerApi(...a) }));

import { changerAcces, listerEtudiants } from "./api";
import { messagePourAcces, MESSAGES_ACCES_COMPTE, TEXTES_ETUDIANTS } from "@/lib/messages";

beforeEach(() => appelerApi.mockReset().mockResolvedValue({ items: [], next_cursor: null }));

describe("client des étudiants", () => {
  it("liste : tri, sens, recherche rognée et curseur opaque transmis tel quel", async () => {
    await listerEtudiants({ tri: "adresse", sens: "asc", q: "  Élé  ", curseur: "abc_-DEF" });
    expect(appelerApi.mock.calls[0][0]).toBe("/api/v1/admin/etudiants?tri=adresse&sens=asc&q=%C3%89l%C3%A9&curseur=abc_-DEF");
  });

  it("liste : recherche vide et curseur absent ne sont pas envoyés", async () => {
    await listerEtudiants({ tri: "derniere_connexion", sens: "desc", q: "   " });
    expect(appelerApi.mock.calls[0][0]).toBe("/api/v1/admin/etudiants?tri=derniere_connexion&sens=desc");
  });

  it("accès : PUT avec le seul booléen, identifiant dans le chemin", async () => {
    await changerAcces("a/b", false);
    expect(appelerApi).toHaveBeenCalledWith("/api/v1/admin/etudiants/a%2Fb/acces", { method: "PUT", body: { actif: false } });
  });
});

describe("textes des étudiants", () => {
  it("ni point d'exclamation ni emoji ; codes dédiés et repli", () => {
    const textes = Object.values(TEXTES_ETUDIANTS).flatMap((v) =>
      typeof v === "string" ? [v] : typeof v === "function" ? [] : Object.values(v),
    );
    for (const t of [...textes, ...Object.values(MESSAGES_ACCES_COMPTE)]) expect(t).not.toMatch(/!|\p{Extended_Pictographic}/u);
    expect(messagePourAcces("ADMIN_NON_DESACTIVABLE")).toBe("Le compte administrateur ne peut pas être désactivé.");
    expect(messagePourAcces("SERVICE_INDISPONIBLE")).toContain("indisponible");
    expect(messagePourAcces(undefined)).toContain("mal passé");
  });
});
