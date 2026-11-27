import { describe, expect, it } from "vitest";
import { MESSAGE_REPLI } from "./erreurs";
import { TEXTES_DETAIL, messagePourDetail } from "./detail-document";

describe("messages du détail d'un document", () => {
  it("messages par code, jamais du serveur ; repli pour un code inconnu", () => {
    expect(messagePourDetail("MATIERE_EXISTANTE")).toBe("Cette matière existe déjà.");
    expect(messagePourDetail("PASSAGE_OBSOLETE")).toBe("Ce passage n'est plus à traiter. La liste a été actualisée.");
    expect(messagePourDetail("DOCUMENT_INTROUVABLE")).toBe("Ce document n'existe plus.");
    expect(messagePourDetail("REQUETE_INVALIDE")).toContain("Votre demande");
    expect(messagePourDetail("???")).toBe(MESSAGE_REPLI);
    expect(messagePourDetail(undefined)).toBe(MESSAGE_REPLI);
  });

  it("textes imposés des dialogues", () => {
    expect(TEXTES_DETAIL.dialogueRenommerTexte(5)).toBe("Le nouveau nom s'appliquera aux 5 documents de cette matière.");
    expect(TEXTES_DETAIL.dialogueAutoriserTexte).toBe("Ce passage sera utilisé pour répondre aux questions.");
    expect(TEXTES_DETAIL.dialogueReindexerTexte).toContain("Les décisions prises sur les passages en quarantaine seront perdues.");
  });

  it("aucun texte avec « ! » ni emoji", () => {
    const textes = JSON.stringify(TEXTES_DETAIL);
    expect(textes).not.toContain("!");
    expect(textes).not.toMatch(/\p{Extended_Pictographic}/u);
  });
});
