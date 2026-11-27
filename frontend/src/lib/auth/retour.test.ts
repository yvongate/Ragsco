import { afterEach, describe, expect, it } from "vitest";
import { consommerRetour, lireRetour, memoriserRetour, retourSur } from "./retour";

afterEach(() => window.sessionStorage.clear());

describe("retourSur", () => {
  it("accepte un chemin interne", () => {
    expect(retourSur("/accueil")).toBe("/accueil");
    expect(retourSur("/sessions/42?x=1#a")).toBe("/sessions/42?x=1#a");
  });

  it.each([
    "https://x.fr",
    "//x.fr",
    "/\\x",
    "\\\\x",
    "javascript:alert(1)",
    "/",
    "/?x=1",
    "/#a",
    "/connexion-expiree",
    "/connexion-expiree?retour=/accueil",
    "/auth/callback",
    "/auth/callback?code=x",
    "/auth",
    "accueil",
    "",
    "/a\tb",
    "/a\nb",
    "/a\u0000b",
    "/a\u007fb",
  ])("refuse %j", (valeur) => {
    expect(retourSur(valeur)).toBeNull();
  });

  it("refuse une valeur absente", () => {
    expect(retourSur(null)).toBeNull();
    expect(retourSur(undefined)).toBeNull();
  });
});

describe("retour mémorisé", () => {
  it("ne mémorise pas une valeur externe", () => {
    memoriserRetour("https://x.fr");
    expect(lireRetour()).toBeNull();
  });

  it("mémorise puis consomme un chemin interne", () => {
    memoriserRetour("/accueil");
    expect(consommerRetour()).toBe("/accueil");
    expect(consommerRetour()).toBeNull();
  });

  it("revalide à la lecture une valeur falsifiée dans le stockage", () => {
    window.sessionStorage.setItem("ragsco:retour", "//x.fr");
    expect(lireRetour()).toBeNull();
  });

  it("ne casse pas si le stockage lève", () => {
    const original = Storage.prototype.getItem;
    Storage.prototype.getItem = () => {
      throw new Error("indisponible");
    };
    try {
      expect(lireRetour()).toBeNull();
    } finally {
      Storage.prototype.getItem = original;
    }
  });
});
