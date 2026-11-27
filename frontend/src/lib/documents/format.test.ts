import { describe, expect, it } from "vitest";
import { estUuid, etiquetteFormat, formaterDate, formaterTaille, nomSansExtension } from "./format";

describe("formats des documents", () => {
  it("taille en o, Ko et Mo", () => {
    expect(formaterTaille(512)).toBe("512 o");
    expect(formaterTaille(1536).replace(/\s/g, " ")).toBe("1,5 Ko");
    expect(formaterTaille(4 * 1024 * 1024).replace(/\s/g, " ")).toBe("4 Mo");
  });

  it("date au format français", () => {
    expect(formaterDate("2026-11-13T12:00:00Z")).toBe("13/11/2026");
    expect(formaterDate("n'importe quoi")).toBe("");
  });

  it("nom sans extension", () => {
    expect(nomSansExtension("Cours TCP.pdf")).toBe("Cours TCP");
    expect(nomSansExtension("a.b.pdf")).toBe("a.b");
    expect(nomSansExtension(".pdf")).toBe(".pdf");
    expect(nomSansExtension("sans")).toBe("sans");
  });

  it("valide un UUID", () => {
    expect(estUuid("123e4567-e89b-12d3-a456-426614174000")).toBe(true);
    expect(estUuid("<script>")).toBe(false);
    expect(estUuid(null)).toBe(false);
  });

  it("taille juste sous 1 Mio : « 1,0 Mo », jamais « 1 024 Ko »", () => {
    expect(formaterTaille(1024 * 1024 - 1)).toBe("1,0 Mo");
    expect(formaterTaille(1024 * 1024 - 60).replace(/\s/g, " ")).toBe("1 023,9 Ko");
    expect(formaterTaille(1024 * 1024 - 1024).replace(/\s/g, " ")).toBe("1 023 Ko".replace(/\s/g, " "));
    expect(formaterTaille(1024 * 1024).replace(/\s/g, " ")).toBe("1 Mo");
  });

  it("date selon le fuseau de Paris, quel que soit le fuseau du navigateur (frontière 23:30Z)", () => {
    expect(formaterDate("2026-11-13T23:30:00Z")).toBe("14/11/2026");
    expect(formaterDate("2026-07-13T22:30:00Z")).toBe("14/07/2026");
    expect(formaterDate("2026-11-13T22:30:00Z")).toBe("13/11/2026");
  });

  it("étiquette de format depuis la donnée", () => {
    expect(etiquetteFormat("pdf")).toBe("PDF");
    expect(etiquetteFormat("docx")).toBe("DOCX");
  });
});
