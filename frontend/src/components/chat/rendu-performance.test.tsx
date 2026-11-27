import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DELAI_RENDU_MS, Reponse } from "./reponse";

// Compte les analyses Markdown : le plugin local est instancié à chaque analyse par react-markdown.
const analyses = vi.hoisted(() => ({ n: 0 }));
vi.mock("@/lib/markdown-assaini", async (importOriginal) => {
  const m = await importOriginal<typeof import("@/lib/markdown-assaini")>();
  return {
    ...m,
    remarqueHtmlEnTexte: () => {
      analyses.n++;
      return m.remarqueHtmlEnTexte();
    },
  };
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("performance : réponse de 50 000 caractères reçue en petits jetons", () => {
  it("le nombre d'analyses Markdown est borné par le temps, pas par le nombre de jetons", () => {
    vi.useFakeTimers();
    analyses.n = 0;
    const JETON = "mot est ";
    const NB_JETONS = 6250; // 8 caractères x 6 250 = 50 000
    let texte = "";
    const { rerender } = render(<Reponse texte="" enGeneration animee />);
    for (let i = 0; i < NB_JETONS; i++) {
      texte += JETON;
      rerender(<Reponse texte={texte} enGeneration animee />);
      // 5 ms simulées entre deux jetons, soit environ 31 s de flux.
      if (i % 16 === 15) act(() => void vi.advanceTimersByTime(80));
    }
    expect(texte.length).toBe(50_000);
    const pendantLeFlux = analyses.n;
    // Un jeton sur 16 laisse passer un délai de 80 ms : au plus ~NB_JETONS / 16 analyses (+ marge), loin de 6 250.
    expect(pendantLeFlux).toBeLessThanOrEqual(Math.ceil(NB_JETONS / 16) + 2);
    expect(pendantLeFlux).toBeLessThan(NB_JETONS / 10);

    // Fin de génération : rendu final immédiat, une seule analyse de plus.
    rerender(<Reponse texte={texte} />);
    expect(analyses.n).toBeLessThanOrEqual(pendantLeFlux + 1);
    expect(screen.getByRole("article").textContent).toContain("mot est mot est");
    expect(DELAI_RENDU_MS).toBeGreaterThanOrEqual(50);
  });

  it("sans écoulement du temps : une seule analyse malgré des milliers de jetons", () => {
    vi.useFakeTimers();
    analyses.n = 0;
    let texte = "";
    const { rerender } = render(<Reponse texte="" enGeneration />);
    const base = analyses.n;
    for (let i = 0; i < 3000; i++) {
      texte += "a ";
      rerender(<Reponse texte={texte} enGeneration />);
    }
    expect(analyses.n - base).toBe(0);
    act(() => void vi.advanceTimersByTime(DELAI_RENDU_MS));
    expect(analyses.n - base).toBe(1);
  });
});
