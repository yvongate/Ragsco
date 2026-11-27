import { describe, expect, it } from "vitest";
import { estCodeConnu, MESSAGE_REPLI, MESSAGES_ERREURS, messagePourCode } from "./erreurs";

describe("messages d'erreur", () => {
  it("connaît EMAIL_ABSENT avec le texte dédié", () => {
    expect(estCodeConnu("EMAIL_ABSENT")).toBe(true);
    expect(messagePourCode("EMAIL_ABSENT")).toBe(
      "Votre compte GitHub n'a pas d'adresse e-mail vérifiée. Ajoutez-en une dans vos réglages GitHub, puis réessayez.",
    );
  });

  it("replie sur le texte par défaut pour un code inconnu ou absent", () => {
    expect(messagePourCode("INCONNU")).toBe(MESSAGE_REPLI);
    expect(messagePourCode(undefined)).toBe(MESSAGE_REPLI);
  });

  it("n'utilise ni point d'exclamation ni emoji", () => {
    for (const texte of Object.values(MESSAGES_ERREURS)) {
      expect(texte).not.toMatch(/!|\p{Extended_Pictographic}/u);
    }
  });
});
