import { describe, expect, it } from "vitest";
import { MARQUEUR_HORS_COURS as M, decouperReponse } from "./complement";

const parties = (texte: string, partielle = false) => decouperReponse(texte, { partielle });

describe("decouperReponse : marqueur reconnu", () => {
  it.each([
    [`A [1]\n\n${M}\nB [1]`, "A [1]", "B"],
    [`A [1]\n  ${M}  \r\nB [2][3].`, "A [1]", "B."],
    [`${M}\nB`, "", "B"],
    [`\n\n${M}\n\n    code = 1\n`, "", "    code = 1"],
    [`A [1]\n${M}\n [1] `, "A [1]", ""],
    [`A [1]\n${M}`, "A [1]", ""],
    [`A [1]\n${M}\nVoir \`t[1]\` ici [1].`, "A [1]", "Voir `t[1]` ici."],
    [`\`\`\`\nx[1]\n\`\`\`\n${M}\nB`, "```\nx[1]\n```", "B"],
    [`${M}\n\`\`\`\nx = 1\n\`\`\``, "", "```\nx = 1\n```"],
    [`${M}\n---`, "", ""],
    [`${M}\n\`\`\`\n\`\`\``, "", ""],
  ])("%j", (texte, cours, complement) => {
    expect(parties(texte)).toEqual({ cours, complement, porteMarqueur: true });
  });

  it.each([
    ["élément de liste suivi d'un paragraphe indenté", "- point\n\n    suite [1].", "- point\n\n    suite."],
    ["bloc clôturé dans une citation", "> ```\n> x [1]\n> ```", "> ```\n> x [1]\n> ```"],
    ["bloc clôturé dans un élément de liste", "- ```\n  x [1]\n  ```", "- ```\n  x [1]\n  ```"],
    ["lien", "[1](https://x.fr)", "[1](https://x.fr)"],
    ["définition de lien", "[1]: https://x.fr", "[1]: https://x.fr"],
  ])("complément, %s", (_nom, recu, attendu) => {
    expect(parties(`${M}\n${recu}`).complement).toBe(attendu);
  });

  it.each(["[", "[1", "[1, 2"])("complément partiel : %j en fin de bloc de code est conservé, hors code il est masqué", (fin) => {
    const code = `\`\`\`\nx = ${fin}`;
    expect(parties(`${M}\n${code}`, true).complement).toBe(code);
    expect(parties(`${M}\nB ${fin}`, true).complement).toBe("B");
  });

  it("retire tout [n] hors code du complément, y compris après une parenthèse de prose ; le reste est intact", () => {
    const b = "B (ou procédé)[1], f(x)[1], tab[1], [2024], [0, 1] et [1, 2].\n\n```\ny [1]\n```";
    expect(parties(`${M}\n${b}`).complement).toBe(
      "B (ou procédé), f(x)[1], tab[1], [2024], [0, 1] et.\n\n```\ny [1]\n```",
    );
  });
});

describe("decouperReponse : marqueur non reconnu, aucun bloc", () => {
  it.each([
    [`A\n${M}\nB\n${M}\nC`, "A\nB\nC"],
    [`A ${M} B`, "A  B"],
    [`A\n${M} B`, "A\n B"],
    [`A\n- ${M}\nB`, "A\n- \nB"],
    [`A\n[[HORS_${M}COURS]]\nB`, "A\nB"],
    [`A \`\`\` x\n${M}\nB`, "A ``` x\nB"],
  ])("%j : occurrences hors code retirées", (texte, cours) => {
    expect(parties(texte)).toEqual({ cours, complement: "", porteMarqueur: true });
  });

  it.each([
    `A\n\`\`\`\n${M}\n\`\`\`\nB`,
    `A\n\`\`\`\nnon fermé\n${M}\nB`,
    `A\n~~~\n${M}\n~~~`,
    `A\n\`\`\`\`\n\`\`\`\n${M}\n\`\`\`\``,
    `Le code \`${M}\` sépare.`,
    `A\n\n    ${M}\nB`,
  ])("%j : dans du code, texte inchangé", (texte) => {
    expect(parties(texte)).toEqual({ cours: texte, complement: "", porteMarqueur: false });
    expect(parties(texte, true).cours).toBe(texte);
  });

  it("une occurrence dans du code et une seule sur sa ligne : répété, donc aucun bloc ; celle du code reste", () => {
    expect(parties(`\`${M}\`\n${M}\nB`)).toEqual({ cours: `\`${M}\`\nB`, complement: "", porteMarqueur: true });
  });

  it("texte sans marqueur : strictement inchangé", () => {
    for (const texte of ["", "  A [1]\n\n", "tab[[0]] et [lien](u)", "Voir [["]) expect(parties(texte).cours).toBe(texte);
  });
});

describe("decouperReponse : début de marqueur (génération, interruption, erreur)", () => {
  it.each(["[[", "[[HORS_", "[[HORS_COURS", "[[HORS_COURS]"])("%j en fin de texte est masqué", (fin) => {
    expect(parties(`A\n\n${fin}`, true).cours.trimEnd()).toBe("A");
    expect(parties(`A ${fin}`, true).cours).toBe("A ");
  });

  it("après un complément, un second début de marqueur est masqué et le bloc demeure ; un numéro incomplet aussi", () => {
    expect(parties(`A\n${M}\nB [[HORS`, true).complement).toBe("B");
    expect(parties(`A\n${M}\nB [1`, true).complement).toBe("B");
  });

  it("dans un bloc de code, un début de marqueur reste affiché", () => {
    expect(parties("```\n[[HORS_", true).cours).toBe("```\n[[HORS_");
  });
});
