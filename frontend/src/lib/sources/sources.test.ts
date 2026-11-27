import { describe, expect, it } from "vitest";
import { decouperMarqueurs, masquerMarqueurPartiel } from "./citations";
import { coupureAuMilieu, nombreChipsVisibles, numeroDePage, sectionDe, sourcesDeCours } from "./presentation";
import type { SourceAffichee } from "./presentation";

const connus = (...n: number[]) => new Set(n);
/** Texte restitué : citations en `{1,3}` pour les distinguer du texte intact. */
const rendu = (v: string, c: ReadonlySet<number>, avant = "", apres = "") =>
  decouperMarqueurs(v, c, avant, apres)
    .map((p) => (p.t === "texte" ? p.v : `{${p.n.join(",")}}`))
    .join("");

describe("decouperMarqueurs : mêmes règles que le serveur", () => {
  it("reconnaît [1], [1][3] et les variantes [1, 2], [1,2], [ 1 ], [1;2]", () => {
    const c = connus(1, 2, 3);
    expect(rendu("a [1].", c)).toBe("a {1}.");
    expect(rendu("a [1][3].", c)).toBe("a {1,3}.");
    expect(rendu("a [1, 2].", c)).toBe("a {1,2}.");
    expect(rendu("a [1,2].", c)).toBe("a {1,2}.");
    expect(rendu("a [ 1 ].", c)).toBe("a {1}.");
    expect(rendu("a [1;2].", c)).toBe("a {1,2}.");
  });

  it("fusionne les citations adjacentes, même séparées par des blancs", () => {
    expect(rendu("a [1] [2] b", connus(1, 2))).toBe("a {1,2} b");
    expect(rendu("a [2][2]", connus(2))).toBe("a {2}");
  });

  it("retire un marqueur inconnu avec le blanc qui le précède", () => {
    expect(rendu("Le routage [9].", connus(1))).toBe("Le routage.");
    expect(rendu("a [9] b", connus(1))).toBe("a b");
    expect(rendu("a [1][9].", connus(1))).toBe("a {1}.");
    expect(rendu("a [1, 9].", connus(1))).toBe("a {1}.");
  });

  it("masque tous les marqueurs tant qu'aucune source n'est connue", () => {
    expect(rendu("a [1] et b [2, 3].", connus())).toBe("a et b.");
  });

  it("laisse intacts [0], [0, 1], [2024], [007] et [a, b]", () => {
    const c = connus(1, 2);
    for (const t of ["[0]", "[0, 1]", "[2024]", "[007]", "[a, b]", "[1-3]"]) expect(rendu(`x ${t} y`, c)).toBe(`x ${t} y`);
  });

  it("laisse intact un marqueur collé à un mot, suivi de ( ou de :", () => {
    const c = connus(1);
    expect(rendu("tab[1]", c)).toBe("tab[1]");
    expect(rendu("f(x)[1]", c)).toBe("f(x)[1]");
    expect(rendu("a_[1]", c)).toBe("a_[1]");
    expect(rendu("[1](http://x)", c)).toBe("[1](http://x)");
    expect(rendu("[1]: http://x", c)).toBe("[1]: http://x");
  });

  it("tient compte du texte voisin du nœud", () => {
    expect(rendu("[1]", connus(1), "e", "")).toBe("[1]");
    expect(rendu("[1]", connus(1), "*", "")).toBe("{1}");
    expect(rendu("[1]", connus(1), "", ":")).toBe("[1]");
  });

  it("masque un marqueur encore incomplet en fin de flux", () => {
    expect(masquerMarqueurPartiel("texte [1, ")).toBe("texte ");
    expect(masquerMarqueurPartiel("texte [")).toBe("texte ");
    expect(masquerMarqueurPartiel("texte [1]")).toBe("texte [1]");
  });
});

describe("présentation des sources", () => {
  const s = (ordre: number, type: SourceAffichee["type"] = "cours"): SourceAffichee => ({ id: `i${ordre}`, ordre, type, titre: `T${ordre}` });

  it("trie par ordre (trous conservés), ignore le web et les doublons", () => {
    expect(sourcesDeCours([s(3), s(1), s(3), s(2, "web"), s(5, "visuel")]).map((x) => x.ordre)).toEqual([1, 3, 5]);
    expect(sourcesDeCours(null)).toEqual([]);
  });

  it("lit la page et la section, jamais p. 0", () => {
    expect(numeroDePage("p. 12")).toBe(12);
    expect(numeroDePage("p. 3, Routage")).toBe(3);
    expect(sectionDe("p. 3, Routage")).toBe("Routage");
    expect(numeroDePage("p. 0")).toBeNull();
    expect(numeroDePage(null)).toBeNull();
    expect(numeroDePage("")).toBeNull();
    expect(sectionDe("p. 3")).toBeNull();
  });

  it("coupe le nom au milieu en gardant l'extension", () => {
    const { debut, fin } = coupureAuMilieu("Reseaux_informatiques.pdf");
    expect(fin).toBe("ques.pdf");
    expect(debut + fin).toBe("Reseaux_informatiques.pdf");
    expect(coupureAuMilieu("court.pdf")).toEqual({ debut: "court.pdf", fin: "" });
    const sans = coupureAuMilieu("Un_document_sans_extension");
    expect(sans.debut + sans.fin).toBe("Un_document_sans_extension");
    expect(sans.fin.length).toBe(6);
  });

  it("calcule les chips visibles sur 2 lignes avec le bouton « +N sources »", () => {
    expect(nombreChipsVisibles([100, 100], 80, 300)).toBeNull();
    expect(nombreChipsVisibles([100, 100, 100, 100], 80, 220)).toBeNull(); // 2 par ligne
    // 6 chips de 100 px dans 220 px : 2 par ligne, 3 lignes ; 3 chips + bouton tiennent sur 2 lignes
    expect(nombreChipsVisibles(Array(6).fill(100), 80, 220)).toBe(3);
    expect(nombreChipsVisibles(Array(6).fill(100), 80, 0)).toBeNull();
  });
});
