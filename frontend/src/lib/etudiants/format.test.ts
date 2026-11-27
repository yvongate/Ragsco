import { describe, expect, it } from "vitest";
import { formaterDerniereConnexion, formaterHeure } from "./format";

// Instant de référence : samedi 14 novembre 2026, 15 h 30 à Paris (UTC+1 en novembre).
const MAINTENANT = new Date("2026-11-14T14:30:00Z");

describe("dernière connexion relative", () => {
  it("aujourd'hui : heure sans zéro de tête, minutes sur deux chiffres", () => {
    expect(formaterDerniereConnexion("2026-11-14T08:02:00Z", MAINTENANT)).toBe("Aujourd'hui, 9 h 02");
  });

  it("hier", () => {
    expect(formaterDerniereConnexion("2026-11-13T20:40:00Z", MAINTENANT)).toBe("Hier, 21 h 40");
  });

  it("le jour civil de Paris décide, pas l'écart de 24 heures", () => {
    // 23 h 30 UTC la veille = 0 h 30 à Paris : « Aujourd'hui ».
    expect(formaterDerniereConnexion("2026-11-13T23:30:00Z", MAINTENANT)).toBe("Aujourd'hui, 0 h 30");
    // Hier 22 h UTC = 23 h à Paris : « Hier ».
    expect(formaterDerniereConnexion("2026-11-13T22:00:00Z", MAINTENANT)).toBe("Hier, 23 h 00");
  });

  it("plus ancien : la date", () => {
    expect(formaterDerniereConnexion("2026-11-12T10:00:00Z", MAINTENANT)).toBe("12/11/2026");
    expect(formaterDerniereConnexion("2025-01-05T10:00:00Z", MAINTENANT)).toBe("05/01/2025");
  });

  it("changement d'heure : hier reste hier", () => {
    // Dimanche 25 octobre 2026 : fin de l'heure d'été à Paris.
    const lundi = new Date("2026-10-26T10:00:00Z");
    expect(formaterDerniereConnexion("2026-10-25T10:00:00Z", lundi)).toBe("Hier, 11 h 00");
  });

  it("jamais connecté ou valeur illisible", () => {
    expect(formaterDerniereConnexion(null, MAINTENANT)).toBe("Jamais connecté");
    expect(formaterDerniereConnexion("pas une date", MAINTENANT)).toBe("Jamais connecté");
  });

  it("formaterHeure", () => {
    expect(formaterHeure(new Date("2026-11-14T22:05:00Z"))).toBe("23 h 05");
  });
});
