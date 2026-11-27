import { describe, expect, it } from "vitest";
import {
  MESSAGE_CONVERTIR_EN_PDF,
  MESSAGES_IMPORT,
  formatBureautiqueParExtension,
  messagePourImport,
} from "./documents";

describe("messagePourImport (story 2.6)", () => {
  it("415 Word ou PowerPoint : message de conversion", () => {
    expect(MESSAGE_CONVERTIR_EN_PDF).toBe("Convertissez ce fichier en PDF avant l'import.");
    expect(messagePourImport("FORMAT_NON_PRIS_EN_CHARGE", "docx")).toBe(MESSAGE_CONVERTIR_EN_PDF);
    expect(messagePourImport("FORMAT_NON_PRIS_EN_CHARGE", "pptx")).toBe(MESSAGE_CONVERTIR_EN_PDF);
  });

  it("415 sans détail, détail inconnu ou nul : « Format non pris en charge. »", () => {
    for (const detail of [undefined, null, "", "xlsx", "zip", "DOCX", "constructor"]) {
      expect(messagePourImport("FORMAT_NON_PRIS_EN_CHARGE", detail)).toBe("Format non pris en charge.");
    }
  });

  it("le détail ne compte que pour FORMAT_NON_PRIS_EN_CHARGE", () => {
    expect(messagePourImport("FICHIER_REFUSE", "docx")).toBe(MESSAGES_IMPORT.FICHIER_REFUSE);
    expect(messagePourImport("DOUBLON", "pptx")).toBe(MESSAGES_IMPORT.DOUBLON);
    expect(messagePourImport("SERVICE_INDISPONIBLE", "docx")).toBeUndefined();
  });
});

describe("formatBureautiqueParExtension", () => {
  it.each([
    ["a.docx", "docx"],
    ["a.doc", "docx"],
    ["a.PPTX", "pptx"],
    ["a.ppt", "pptx"],
    ["mon.cours.pptx", "pptx"],
  ])("%s -> %s", (nom, format) => {
    expect(formatBureautiqueParExtension(nom)).toBe(format);
  });

  it.each(["a.pdf", "docx", "a.docx.pdf", "a.xlsx", "a.docm", "", "a."])("%s -> aucun", (nom) => {
    expect(formatBureautiqueParExtension(nom)).toBeUndefined();
  });
});
