import { describe, expect, it } from "vitest";
import { MESSAGES_ERREURS, TEXTES_ACCES_REFUSE, TEXTES_CONNEXION, TEXTES_ESPACES, TEXTES_EXPIRATION } from ".";

const GROUPES = {
  connexion: Object.values(TEXTES_CONNEXION),
  expiration: Object.values(TEXTES_EXPIRATION),
  accesRefuse: Object.values(TEXTES_ACCES_REFUSE),
  espaces: Object.values(TEXTES_ESPACES),
  erreurs: Object.values(MESSAGES_ERREURS),
};

describe("textes de connexion", () => {
  it("aucun point d'exclamation, jamais « Accès interdit » ni « Accès non autorisé »", () => {
    for (const texte of Object.values(GROUPES).flat()) {
      expect(texte).not.toContain("!");
      expect(texte).not.toMatch(/Accès interdit|Accès non autorisé/i);
    }
  });

  it("aucun mot « session » dans les textes de connexion, d'expiration et d'accès refusé", () => {
    for (const texte of [...GROUPES.connexion, ...GROUPES.expiration, ...GROUPES.accesRefuse]) {
      expect(texte.toLowerCase()).not.toContain("session");
    }
  });
});
