import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { ContenuMarkdown } from "./markdown";
import type { SourceAffichee } from "@/lib/sources/presentation";

// Intégration des marqueurs [n] dans le rendu Markdown complet : seuls les nœuds texte sont transformés.

const src = (ordre: number): SourceAffichee => ({
  id: `00000000-0000-4000-8000-0000000003${String(ordre).padStart(2, "0")}`,
  ordre,
  type: "cours",
  titre: `Doc${ordre}.pdf`,
  page_ou_section: `p. ${ordre}`,
});
const SOURCES = [src(1), src(2)];

function rendre(texte: string, sources: readonly SourceAffichee[] | null = SOURCES) {
  const { container } = render(<ContenuMarkdown texte={texte} cle="m" sources={sources ?? undefined} />);
  return container;
}
const boutons = (c: HTMLElement) => Array.from(c.querySelectorAll("button[data-citation]"));

afterEach(cleanup);

describe("citations dans le Markdown rendu", () => {
  it("bloc de code et code en ligne : marqueur intact, aucune citation", () => {
    const c = rendre("```\ntab [1]\n```\n\net `x [2]` fin");
    expect(boutons(c)).toHaveLength(0);
    expect(c.querySelector("pre")?.textContent).toContain("tab [1]");
    expect(c.querySelector("p code")?.textContent).toBe("x [2]");
  });

  it("dans un lien : texte intact, jamais un bouton dans le lien", () => {
    const c = rendre("[voir [1]](https://exemple.fr)");
    const a = c.querySelector("a");
    expect(a?.textContent).toBe("voir [1]");
    expect(boutons(c)).toHaveLength(0);
    const ref = rendre("[voir [2]][r]\n\n[r]: https://exemple.fr");
    expect(ref.querySelector("a")?.textContent).toBe("voir [2]");
    expect(boutons(ref)).toHaveLength(0);
  });

  it("dans le gras, un tableau et une liste : citations actives", () => {
    const gras = rendre("**fiable [1]**");
    expect(gras.querySelector("strong button[data-citation]")).not.toBeNull();
    const tableau = rendre("| a | b |\n|---|---|\n| x [1] | y [2] |");
    expect(tableau.querySelectorAll("td button[data-citation]")).toHaveLength(2);
    const liste = rendre("- point [2]\n- autre [1]");
    expect(liste.querySelectorAll("li button[data-citation]")).toHaveLength(2);
  });

  it("[1][2] et [1] [2] adjacents : un seul bouton ; [0, 1], [2024], collé à un mot, suivi de ( : texte", () => {
    expect(boutons(rendre("a [1][2]."))).toHaveLength(1);
    expect(boutons(rendre("a [1] [2]."))).toHaveLength(1);
    const c = rendre("[0, 1] et [2024] et mot[1] et [1](https://x.fr) et [1]: x");
    expect(boutons(c)).toHaveLength(0);
    expect(c.textContent).toContain("[0, 1]");
    expect(c.textContent).toContain("[2024]");
    expect(c.textContent).toContain("mot[1]");
  });

  it("marqueur inconnu retiré, source absente = tout masqué, `undefined` = rien traité", () => {
    expect(rendre("Fait [9] ici.").textContent).toBe("Fait ici.");
    const masque = rendre("Fait [1] ici.", []);
    expect(masque.textContent).toBe("Fait ici.");
    expect(boutons(masque)).toHaveLength(0);
    expect(rendre("Fait [1] ici.", null).textContent).toBe("Fait [1] ici.");
  });

  it("frontières de nœuds : `**gras**[1]` est une citation, `[lien](u)[1]` est collé (comme le serveur)", () => {
    expect(boutons(rendre("**gras**[1] fin"))).toHaveLength(1);
    const c = rendre("[lien](https://exemple.fr)[1] fin");
    expect(boutons(c)).toHaveLength(0);
    expect(c.textContent).toContain("[1]");
  });

  it("repli texte brut (réponse trop longue) : aucune réécriture dans les blocs de code", () => {
    const long = "a".repeat(100_001);
    const c = rendre(`Fait [9] ici et [1].\n\`\`\`\ncode [9]\n\`\`\`\n${long}`);
    const texte = c.textContent ?? "";
    expect(texte).toContain("Fait ici et [1].");
    expect(texte).toContain("code [9]");
    expect(texte.match(/\[9\]/g)).toHaveLength(1);
    expect(boutons(c)).toHaveLength(0);
  });
});
