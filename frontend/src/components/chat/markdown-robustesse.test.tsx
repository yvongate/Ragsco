import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ContenuMarkdown } from "@/components/chat/markdown";
import { MAX_CARACTERES_MARKDOWN, MAX_PROFONDEUR_MARKDOWN, limiteMarkdownDepassee } from "@/lib/markdown-assaini";
import { TEXTES_REPONSE } from "@/lib/messages";

// Simule un échec de l'analyseur sur un texte donné (le plugin local est exécuté pendant le rendu).
vi.mock("@/lib/markdown-assaini", async (importOriginal) => {
  const m = await importOriginal<typeof import("@/lib/markdown-assaini")>();
  return {
    ...m,
    remarqueHtmlEnTexte: () => {
      const reel = m.remarqueHtmlEnTexte();
      return (arbre: Parameters<typeof reel>[0]) => {
        if (JSON.stringify(arbre).includes("EXPLOSION")) throw new Error("échec simulé de l'analyseur");
        return reel(arbre);
      };
    },
  };
});

afterEach(cleanup);

const rendre = (texte: string) => render(<ContenuMarkdown texte={texte} />);
const NL = String.fromCharCode(10);

describe("ErrorBoundary du rendu Markdown", () => {
  it("un échec de l'analyseur ne plante pas la page : repli en texte brut du contenu", () => {
    const erreurs = vi.spyOn(console, "error").mockImplementation(() => {});
    const { container } = rendre("# Titre EXPLOSION **gras**");
    expect(container.textContent).toContain("# Titre EXPLOSION **gras**");
    expect(container.querySelector("h2, strong")).toBeNull();
    expect(screen.getByText(TEXTES_REPONSE.sansMiseEnForme)).toBeTruthy();
    erreurs.mockRestore();
  });

  it("le rendu normal reprend dès que le texte change", () => {
    const erreurs = vi.spyOn(console, "error").mockImplementation(() => {});
    const { rerender, container } = rendre("EXPLOSION");
    expect(screen.getByText(TEXTES_REPONSE.sansMiseEnForme)).toBeTruthy();
    rerender(<ContenuMarkdown texte="**réparé**" />);
    expect(container.querySelector("strong")?.textContent).toBe("réparé");
    erreurs.mockRestore();
  });
});

describe("limites du rendu Markdown (taille et imbrication)", () => {
  it("10 000 chevrons : texte brut immédiat, sans erreur ni blocage", () => {
    const texte = ">".repeat(10_000) + " fin";
    expect(limiteMarkdownDepassee(texte)).toBe("profondeur");
    const t0 = Date.now();
    const { container } = rendre(texte);
    expect(Date.now() - t0).toBeLessThan(2000);
    expect(container.querySelector("blockquote")).toBeNull();
    expect(screen.getByText(TEXTES_REPONSE.sansMiseEnForme)).toBeTruthy();
    expect(container.textContent).toContain(">>>>");
  });

  it("citations imbriquées sur plusieurs lignes et chevrons espacés", () => {
    const texte = Array.from({ length: 5 }, () => "> ".repeat(MAX_PROFONDEUR_MARKDOWN + 1) + "x").join(NL);
    expect(limiteMarkdownDepassee(texte)).toBe("profondeur");
  });

  it("listes imbriquées très profondes (indentation) : texte brut", () => {
    const texte = Array.from({ length: 200 }, (_, i) => " ".repeat(2 * i) + "- niveau " + i).join(NL);
    expect(limiteMarkdownDepassee(texte)).toBe("profondeur");
    const { container } = rendre(texte);
    expect(container.querySelectorAll("ul")).toHaveLength(0);
    expect(container.textContent).toContain("niveau 199");
  });

  it("listes imbriquées sur une seule ligne (« - - - - x ») : texte brut", () => {
    expect(limiteMarkdownDepassee("- ".repeat(5000) + "x")).toBe("profondeur");
    expect(limiteMarkdownDepassee("1. ".repeat(5000) + "x")).toBe("profondeur");
  });

  it("imbrication raisonnable : rendu Markdown normal", () => {
    const texte = "> citation\n> > sous-citation\n\n- a\n  - b\n    - c\n";
    expect(limiteMarkdownDepassee(texte)).toBeNull();
    const { container } = rendre(texte);
    expect(container.querySelectorAll("blockquote")).toHaveLength(2);
    expect(container.querySelectorAll("ul")).toHaveLength(3);
  });

  it("les blocs de code ne comptent pas dans la profondeur", () => {
    const texte = "```" + NL + ">".repeat(500) + NL + "```";
    expect(limiteMarkdownDepassee(texte)).toBeNull();
  });

  it("réponse plus longue que le plafond : texte brut avec message", () => {
    const texte = "a".repeat(MAX_CARACTERES_MARKDOWN + 1);
    expect(limiteMarkdownDepassee(texte)).toBe("taille");
    const { container } = rendre(texte);
    expect(screen.getByText(TEXTES_REPONSE.sansMiseEnForme)).toBeTruthy();
    expect(container.textContent?.length).toBeGreaterThan(MAX_CARACTERES_MARKDOWN);
  });

  it("le repli n'interprète aucun HTML", () => {
    const { container } = rendre(">".repeat(100) + " <img src=x onerror=1><script>1</script>");
    expect(container.querySelectorAll("img, script")).toHaveLength(0);
  });
});

describe("liens : espaces réels, texte trompeur, bloc de code focalisable", () => {
  it("adresse avec espace ou retour à la ligne réels (au niveau rendu) : jamais de lien", () => {
    const { container } = rendre(
      "[a](<https://exa mple.fr>) [b](<javascript:alert(1)>) [c](<https://x.fr/ y>) [d]( https://e.fr )",
    );
    const hrefs = Array.from(container.querySelectorAll("a")).map((a) => a.getAttribute("href"));
    hrefs.forEach((h) => expect(h).toMatch(/^https:\/\/\S+$/)); // espaces encodés par l'analyseur, jamais bruts
    expect(hrefs.some((h) => h?.includes("exa"))).toBe(false);
    expect(hrefs.some((h) => h?.startsWith("javascript"))).toBe(false);
    expect(container.innerHTML).not.toContain("exa mple");
    const brut = rendre("[e](https://exemple.fr/a" + NL + "b) puis [f](<https://x.fr/a" + NL + "b>)");
    expect(brut.container.querySelectorAll("a[href*='\\n']")).toHaveLength(0);
  });

  it("limite documentée : un lien http(s) au texte trompeur reste un lien (destination non affichée)", () => {
    const { container } = rendre("[https://ma-banque.fr](https://pirate.test/login)");
    const a = container.querySelector("a")!;
    expect(a.textContent).toBe("https://ma-banque.fr");
    expect(a.getAttribute("href")).toBe("https://pirate.test/login");
    expect(a.getAttribute("rel")).toBe("noopener noreferrer");
    expect(a.getAttribute("target")).toBe("_blank");
  });

  it("bloc de code : zone focalisable avec rôle explicite et nom cohérent", () => {
    rendre("```" + NL + "x" + NL + "```");
    const bloc = screen.getByRole("group", { name: TEXTES_REPONSE.blocDeCode });
    expect(bloc.tagName).toBe("PRE");
    expect(bloc.getAttribute("tabindex")).toBe("0");
  });
});
