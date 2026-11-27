import { describe, expect, it } from "vitest";
import { initiales } from "./profil";

describe("initiales", () => {
  it("emoji : jamais de paire de substitution coupée", () => {
    expect(initiales({ nom: "😀 Zoé", email: "x@y.z" })).toBe("😀Z");
    expect(initiales({ nom: "😀😀😀", email: "x@y.z" })).toBe("😀😀");
  });

  it("lettre composée et lettre hors plan de base", () => {
    expect(initiales({ nom: "élodie Martin", email: "x@y.z" })).toBe("ÉM");
    expect(initiales({ nom: "𝒜da", email: "x@y.z" })).toBe("𝒜D");
  });

  it("e-mail non latin ou sans caractère exploitable", () => {
    expect(initiales({ nom: null, email: "иван@example.invalid" })).toBe("ИВ");
    expect(initiales({ nom: null, email: "😀@example.invalid" })).toBe("EX");
    expect(initiales({ nom: null, email: "@.-" })).toBe("?");
  });
});
