import { describe, expect, it } from "vitest";
import { serieSurPeriode } from "./api";
import { formaterDateRelative, formaterJourUtc, tronquerAuMilieu } from "./format";

describe("formaterJourUtc", () => {
  it("jour et mois, avec l'année à la demande, sans conversion de fuseau", () => {
    expect(formaterJourUtc("2026-03-12")).toBe("12/03");
    expect(formaterJourUtc("2026-03-12", true)).toBe("12/03/2026");
    expect(formaterJourUtc("2026-01-01")).toBe("01/01");
  });
  it("une valeur inattendue est rendue telle quelle", () => {
    expect(formaterJourUtc("hier")).toBe("hier");
  });
});

describe("formaterDateRelative", () => {
  const maintenant = new Date("2026-03-12T14:00:00Z"); // 15 h à Paris
  it("à l'instant, minutes, heures du jour", () => {
    expect(formaterDateRelative("2026-03-12T13:59:40Z", maintenant)).toBe("à l'instant");
    expect(formaterDateRelative("2026-03-12T13:58:00Z", maintenant)).toBe("il y a 2 min");
    expect(formaterDateRelative("2026-03-12T10:30:00Z", maintenant)).toBe("il y a 3 h");
  });
  it("hier avec l'heure de Paris, puis la date", () => {
    expect(formaterDateRelative("2026-03-11T15:20:00Z", maintenant)).toBe("hier, 16 h 20");
    expect(formaterDateRelative("2026-03-01T10:00:00Z", maintenant)).toBe("01/03/2026");
  });
  it("date illisible : chaîne vide", () => {
    expect(formaterDateRelative("pas une date", maintenant)).toBe("");
  });
});

describe("tronquerAuMilieu", () => {
  it("garde le début et la fin, ne touche pas un nom court", () => {
    expect(tronquerAuMilieu("Cours", 10)).toBe("Cours");
    const court = tronquerAuMilieu("Introduction aux réseaux informatiques.pdf", 20);
    expect(Array.from(court)).toHaveLength(20);
    expect(court.startsWith("Introducti")).toBe(true);
    expect(court.endsWith("ues.pdf")).toBe(true);
    expect(court).toContain("…");
  });
});

describe("serieSurPeriode", () => {
  const serie = Array.from({ length: 30 }, (_, i) => ({ jour: `2026-03-${String(i + 1).padStart(2, "0")}`, n: i }));
  it("30 jours : la série entière ; 7 jours : sa fin", () => {
    expect(serieSurPeriode(serie, 30)).toHaveLength(30);
    const sept = serieSurPeriode(serie, 7);
    expect(sept).toHaveLength(7);
    expect(sept[0].jour).toBe("2026-03-24");
    expect(sept[6].jour).toBe("2026-03-30");
  });
  it("série plus courte que la période : inchangée", () => {
    expect(serieSurPeriode(serie.slice(-3), 7)).toHaveLength(3);
  });
});
