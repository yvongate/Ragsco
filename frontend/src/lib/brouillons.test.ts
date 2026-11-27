import { afterEach, describe, expect, it } from "vitest";
import {
  enregistrerBrouillon,
  lireBrouillon,
  purgerBrouillons,
  supprimerBrouillon,
} from "./brouillons";

afterEach(() => window.localStorage.clear());

describe("brouillons", () => {
  it("conserve un brouillon par identifiant de Session et restitue", () => {
    enregistrerBrouillon("s1", "texte un");
    enregistrerBrouillon("s2", "texte deux");
    expect(lireBrouillon("s1")).toBe("texte un");
    expect(lireBrouillon("s2")).toBe("texte deux");
  });

  it("utilise la clé « accueil » sans identifiant", () => {
    enregistrerBrouillon(null, "bonjour");
    expect(lireBrouillon()).toBe("bonjour");
    expect(window.localStorage.getItem("ragsco:brouillon:accueil")).toBe("bonjour");
  });

  it("supprime un brouillon vide ou demandé", () => {
    enregistrerBrouillon("s1", "a");
    enregistrerBrouillon("s1", "");
    expect(lireBrouillon("s1")).toBeNull();
    enregistrerBrouillon("s1", "b");
    supprimerBrouillon("s1");
    expect(lireBrouillon("s1")).toBeNull();
  });

  it("purge uniquement les brouillons", () => {
    enregistrerBrouillon("s1", "a");
    enregistrerBrouillon(null, "b");
    window.localStorage.setItem("autre", "x");
    purgerBrouillons();
    expect(lireBrouillon("s1")).toBeNull();
    expect(lireBrouillon()).toBeNull();
    expect(window.localStorage.getItem("autre")).toBe("x");
  });

  it("ne lève jamais si le stockage est indisponible", () => {
    const set = Storage.prototype.setItem;
    const get = Storage.prototype.getItem;
    Storage.prototype.setItem = () => {
      throw new Error("plein");
    };
    Storage.prototype.getItem = () => {
      throw new Error("bloqué");
    };
    try {
      expect(() => enregistrerBrouillon("s1", "a")).not.toThrow();
      expect(lireBrouillon("s1")).toBeNull();
      expect(() => purgerBrouillons()).not.toThrow();
    } finally {
      Storage.prototype.setItem = set;
      Storage.prototype.getItem = get;
    }
  });
});
