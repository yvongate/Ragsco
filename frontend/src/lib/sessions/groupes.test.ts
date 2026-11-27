import { describe, expect, it } from "vitest";
import { groupeDe, grouperParDate } from "./groupes";

// Toutes les dates sont construites en heure LOCALE : les cas valent dans n'importe quel fuseau du navigateur.
const L = (a: number, m: number, j: number, h = 12, min = 0) => new Date(a, m - 1, j, h, min, 0, 0);

describe("groupeDe : jours calendaires locaux", () => {
  const maintenant = L(2026, 11, 14, 10, 0);

  it("même jour : aujourd'hui, y compris à 00:05 et à 23:59", () => {
    expect(groupeDe(L(2026, 11, 14, 0, 5), maintenant)).toBe("aujourdhui");
    expect(groupeDe(L(2026, 11, 14, 0, 0), maintenant)).toBe("aujourdhui");
    expect(groupeDe(L(2026, 11, 14, 23, 59), L(2026, 11, 14, 0, 1))).toBe("aujourdhui");
  });

  it("minuit : 23:59 la veille est « hier » même quelques minutes plus tard", () => {
    expect(groupeDe(L(2026, 11, 13, 23, 59), L(2026, 11, 14, 0, 1))).toBe("hier");
    expect(groupeDe(L(2026, 11, 13, 0, 0), maintenant)).toBe("hier");
  });

  it("2 à 7 jours en arrière : 7 derniers jours ; exactement 7 jours inclus, 8 jours exclus", () => {
    expect(groupeDe(L(2026, 11, 12, 23, 0), maintenant)).toBe("septJours");
    expect(groupeDe(L(2026, 11, 7, 0, 0), maintenant)).toBe("septJours"); // exactement 7 jours calendaires
    expect(groupeDe(L(2026, 11, 7, 10, 0), maintenant)).toBe("septJours"); // exactement 7 x 24 h
    expect(groupeDe(L(2026, 11, 6, 23, 59), maintenant)).toBe("plusAncien");
    expect(groupeDe(L(2025, 1, 1), maintenant)).toBe("plusAncien");
  });

  it("changement d'heure : la veille reste « hier » et le jour reste le jour (23 h ou 25 h)", () => {
    // Passages à l'heure d'été et d'hiver (Europe, Amérique du Nord) ; sans effet dans un fuseau sans changement.
    for (const [a, m, j] of [
      [2026, 3, 29],
      [2026, 10, 25],
      [2026, 3, 8],
      [2026, 11, 1],
    ]) {
      expect(groupeDe(L(a, m, j, 0, 30), L(a, m, j, 23, 30))).toBe("aujourdhui");
      expect(groupeDe(L(a, m, j - 1, 23, 30), L(a, m, j, 0, 10))).toBe("hier");
      expect(groupeDe(L(a, m, j, 12), L(a, m, j + 1, 0, 5))).toBe("hier");
      expect(groupeDe(L(a, m, j - 7, 8), L(a, m, j, 22))).toBe("septJours");
      expect(groupeDe(L(a, m, j - 8, 23), L(a, m, j, 1))).toBe("plusAncien");
    }
  });

  it("frontière de mois et d'année", () => {
    expect(groupeDe(L(2026, 2, 28, 22), L(2026, 3, 1, 8))).toBe("hier");
    expect(groupeDe(L(2025, 12, 31, 22), L(2026, 1, 1, 8))).toBe("hier");
    expect(groupeDe(L(2025, 12, 25, 8), L(2026, 1, 1, 8))).toBe("septJours");
    expect(groupeDe(L(2025, 12, 24, 8), L(2026, 1, 1, 8))).toBe("plusAncien");
  });

  it("date dans le futur (horloges décalées) : aujourd'hui", () => {
    expect(groupeDe(L(2026, 11, 15, 9), maintenant)).toBe("aujourdhui");
  });
});

describe("grouperParDate", () => {
  const maintenant = L(2026, 11, 14, 10, 0);
  const s = (id: string, d: Date) => ({ id, maj_le: d.toISOString() });

  it("ordre des groupes fixe, ordre des sessions conservé, groupe vide absent", () => {
    const groupes = grouperParDate(
      [s("a", L(2026, 11, 14, 9)), s("b", L(2026, 11, 14, 8)), s("c", L(2026, 11, 13, 20)), s("d", L(2026, 1, 1))],
      maintenant,
    );
    expect(groupes.map((g) => g.cle)).toEqual(["aujourdhui", "hier", "plusAncien"]);
    expect(groupes[0].sessions.map((x) => x.id)).toEqual(["a", "b"]);
  });

  it("liste vide : aucun groupe ; date illisible : plus ancien", () => {
    expect(grouperParDate([], maintenant)).toEqual([]);
    expect(grouperParDate([{ id: "x", maj_le: "pas une date" }], maintenant)[0].cle).toBe("plusAncien");
  });
});
