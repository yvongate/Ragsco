import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ContenuMarkdown } from "@/components/chat/markdown";
import { ZoneMessages } from "@/components/chat/zone-messages";
import { TEXTES_REPONSE } from "@/lib/messages";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const rendre = (texte: string) => render(<ContenuMarkdown texte={texte} />);
const liens = (c: HTMLElement) => Array.from(c.querySelectorAll("a"));

describe("Markdown assaini : structure", () => {
  it("titres 18 px et 16 px en poids 600, listes, gras, code en ligne", () => {
    const { container } = rendre(
      "# Un\n\n## Deux\n\n### Trois\n\n#### Quatre\n\n- a\n- b\n\n1. x\n2. y\n\n**gras** et `code`",
    );
    const titres = Array.from(container.querySelectorAll("h2, h3, h4, h5"));
    expect(titres).toHaveLength(4);
    expect(titres[0].className).toContain("text-[18px]");
    expect(titres[1].className).toContain("text-[18px]");
    expect(titres[2].className).toContain("text-[16px]");
    expect(titres[3].className).toContain("text-[16px]");
    titres.forEach((t) => expect(t.className).toContain("font-semibold"));
    expect(container.querySelectorAll("ul > li")).toHaveLength(2);
    expect(container.querySelectorAll("ol > li")).toHaveLength(2);
    expect(container.querySelector("strong")?.textContent).toBe("gras");
    expect(container.querySelector("p code")?.textContent).toBe("code");
  });

  it("tableau : défilement horizontal DANS son bloc, jamais dans la page", () => {
    const { container } = rendre("| A | B |\n|---|---|\n| 1 | 2 |\n");
    const bloc = screen.getByRole("region", { name: TEXTES_REPONSE.tableau });
    expect(bloc.className).toContain("overflow-x-auto");
    expect(bloc.className).toContain("max-w-full");
    expect(bloc.contains(container.querySelector("table"))).toBe(true);
    expect(container.querySelectorAll("th")).toHaveLength(2);
    expect(container.querySelectorAll("td")).toHaveLength(2);
  });

  it("aucun style en ligne n'est posé par le rendu (CSP de production)", () => {
    const { container } = rendre("# t\n\n| A |\n|---|\n| 1 |\n\n```\ncode\n```\n\n[l](https://x.fr) ![i](http://x.fr/i.png)");
    expect(container.querySelectorAll("[style]")).toHaveLength(0);
    expect(container.querySelectorAll("style")).toHaveLength(0);
  });
});

describe("Markdown assaini : sécurité (AR-17)", () => {
  it("lien http(s) : target _blank et rel noopener noreferrer", () => {
    const { container } = rendre("[HTTP](http://exemple.fr) et [HTTPS](https://exemple.fr/p?q=1)");
    const a = liens(container);
    expect(a).toHaveLength(2);
    a.forEach((l) => {
      expect(l.getAttribute("target")).toBe("_blank");
      expect(l.getAttribute("rel")).toBe("noopener noreferrer");
    });
    expect(a[1].getAttribute("href")).toBe("https://exemple.fr/p?q=1");
  });

  it("lien autonome (autolien) http(s) accepté, avec les mêmes attributs", () => {
    const { container } = rendre("Voir https://exemple.fr/doc maintenant");
    const [a] = liens(container);
    expect(a.getAttribute("rel")).toBe("noopener noreferrer");
    expect(a.getAttribute("target")).toBe("_blank");
  });

  it.each([
    ["javascript:", "[clic](javascript:alert(1))"],
    ["javascript: en casse mixte", "[clic](JaVaScRiPt:alert(1))"],
    ["javascript: entité décimale", "[clic](&#106;avascript:alert(1))"],
    ["javascript: entité hexadécimale", "[clic](&#x6A;avascript:alert(1))"],
    ["javascript: encodé en pourcentage", "[clic](%6Aavascript:alert(1))"],
    ["javascript: espace initial", "[clic](<%20javascript:alert(1)>)"],
    ["javascript: espace dans le schéma", "[clic](<java script:alert(1)>)"],
    ["javascript: tabulation entité", "[clic](<jav&#x09;ascript:alert(1)>)"],
    ["javascript: autolien", "<javascript:alert(1)>"],
    ["data:", "[clic](data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==)"],
    ["data: en majuscules", "[clic](DATA:text/html,x)"],
    ["vbscript:", "[clic](vbscript:msgbox(1))"],
    ["mailto:", "[clic](mailto:a@b.fr)"],
    ["lien relatif", "[clic](/admin)"],
    ["lien sans schéma", "[clic](//exemple.fr)"],
  ])("%s : rendu en texte brut, aucun lien", (_nom, md) => {
    const { container } = rendre(md);
    expect(container.querySelectorAll("a")).toHaveLength(0);
    expect(container.querySelectorAll("[href]")).toHaveLength(0);
    expect(container.querySelectorAll("[onclick]")).toHaveLength(0);
  });

  it("lien de référence javascript: en texte brut", () => {
    const { container } = rendre("[clic][r]\n\n[r]: javascript:alert(1)");
    expect(container.querySelectorAll("a")).toHaveLength(0);
    expect(container.textContent).toContain("clic");
  });

  it("le texte d'un lien refusé reste lisible", () => {
    rendre("[Ouvrir le cours](javascript:alert(1))");
    expect(screen.getByText("Ouvrir le cours")).toBeTruthy();
  });

  it("image distante : remplacée par son texte alternatif, aucune requête réseau", () => {
    const { container } = rendre("![Schéma du protocole](https://pirate.test/pixel.png) puis ![](http://x.fr/vide.png)");
    expect(container.querySelectorAll("img")).toHaveLength(0);
    expect(container.querySelectorAll("[src]")).toHaveLength(0);
    expect(screen.getByText("Schéma du protocole")).toBeTruthy();
    expect(container.innerHTML).not.toContain("pirate.test");
  });

  it("image de données et image en lien : aucune balise img", () => {
    const { container } = rendre("![a](data:image/png;base64,AAAA) [![b](https://x.fr/i.png)](https://x.fr)");
    expect(container.querySelectorAll("img")).toHaveLength(0);
    expect(liens(container)).toHaveLength(1);
    expect(liens(container)[0].textContent).toBe("b");
  });

  it("HTML brut : <script>, <img onerror>, <iframe> sont inertes (texte littéral)", () => {
    const { container } = rendre(
      "<script>window.pirate = 1</script>\n\nTexte <img src=x onerror=\"window.pirate = 2\"> fin\n\n<iframe src=\"https://pirate.test\"></iframe>\n\n<a href=\"javascript:alert(1)\" onclick=\"x()\">piège</a>",
    );
    expect(container.querySelectorAll("script, img, iframe, a, [onerror], [onclick]")).toHaveLength(0);
    expect(container.textContent).toContain("<script>");
    expect(container.textContent).toContain("<iframe");
    expect((window as unknown as { pirate?: number }).pirate).toBeUndefined();
  });

  it("HTML dans un tableau, un titre et une liste : inerte aussi", () => {
    const { container } = rendre("# <b onclick=1>t</b>\n\n| A |\n|---|\n| <img src=x onerror=1> |\n\n- <script>1</script>");
    expect(container.querySelectorAll("script, img, b, [onerror], [onclick]")).toHaveLength(0);
  });
});

describe("Markdown incomplet pendant le flux", () => {
  it("bloc de code non fermé : rendu en bloc, mise en page préservée", () => {
    const { container } = rendre("Voici :\n\n```python\nprint('a')\nfor i in range(3):");
    const pre = container.querySelector("pre");
    expect(pre).not.toBeNull();
    expect(pre?.className).toContain("overflow-x-auto");
    expect(pre?.textContent).toContain("for i in range(3):");
    expect(screen.getByRole("button", { name: TEXTES_REPONSE.copierLeCode })).toBeTruthy();
  });

  it("tableau non fermé : défilement dans son bloc", () => {
    const { container } = rendre("| A | B |\n|---|---|\n| 1 | 2 |\n| 3 |");
    expect(screen.getByRole("region", { name: TEXTES_REPONSE.tableau })).toBeTruthy();
    expect(container.querySelectorAll("tr").length).toBeGreaterThanOrEqual(3);
  });

  it("entête de tableau seule (sans ligne de séparation) : simple texte", () => {
    const { container } = rendre("| A | B |");
    expect(container.querySelector("table")).toBeNull();
    expect(container.textContent).toContain("| A | B |");
  });

  it("gras non fermé : texte littéral, aucune balise cassée", () => {
    const { container } = rendre("Un **gras non fermé");
    expect(container.querySelector("strong")).toBeNull();
    expect(container.textContent).toContain("**gras non fermé");
  });

  it("lien non fermé : syntaxe littérale ; l'adresse nue éventuellement reconnue reste un lien http(s) sûr", () => {
    const { container } = rendre("Voir [le cours](https://exemple.fr/cou");
    expect(container.textContent).toContain("[le cours](https://exemple.fr/cou");
    liens(container).forEach((a) => {
      expect(a.getAttribute("href")).toMatch(/^https:\/\//);
      expect(a.getAttribute("rel")).toBe("noopener noreferrer");
    });
  });

  it("lien javascript: non fermé : texte littéral", () => {
    const { container } = rendre("[x](javascript:alert(1");
    expect(container.querySelectorAll("a")).toHaveLength(0);
  });

  it("texte vide : aucun élément", () => {
    const { container } = rendre("");
    expect(container.querySelectorAll("p, pre, table")).toHaveLength(0);
  });
});

describe("Bloc de code : bouton « Copier »", () => {
  let ecrire: ReturnType<typeof vi.fn>;
  beforeEach(() => {
    ecrire = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText: ecrire }, configurable: true });
  });
  afterEach(() => {
    Reflect.deleteProperty(navigator, "clipboard");
  });

  const deuxBlocs = "```js\nconst a = 1;\n```\n\ntexte\n\n```\nligne 1\nligne 2\n```";

  it("un bouton par bloc, nom accessible contenant « Copier »", () => {
    rendre(deuxBlocs);
    const boutons = screen.getAllByRole("button", { name: /Copier/ });
    expect(boutons).toHaveLength(2);
    expect(boutons[0].textContent).toBe(TEXTES_REPONSE.copier);
    expect(boutons[0].className).toContain("min-h-touch");
  });

  it("copie le code du bon bloc et affiche le toast « Code copié » (role=status)", async () => {
    rendre(deuxBlocs);
    const boutons = screen.getAllByRole("button", { name: /Copier/ });
    await act(async () => {
      fireEvent.click(boutons[1]);
    });
    expect(ecrire).toHaveBeenCalledWith("ligne 1\nligne 2");
    const statuts = screen.getAllByRole("status");
    expect(statuts.some((s) => s.textContent === TEXTES_REPONSE.codeCopie)).toBe(true);
    await act(async () => {
      fireEvent.click(boutons[0]);
    });
    expect(ecrire).toHaveBeenLastCalledWith("const a = 1;");
  });

  it("échec du presse-papiers : message d'échec, aucune exception", async () => {
    ecrire.mockRejectedValue(new Error("refusé"));
    rendre(deuxBlocs);
    await act(async () => {
      fireEvent.click(screen.getAllByRole("button", { name: /Copier/ })[0]);
    });
    expect(screen.getAllByRole("status").some((s) => s.textContent === TEXTES_REPONSE.copieImpossible)).toBe(true);
    expect(screen.queryByText(TEXTES_REPONSE.codeCopie)).toBeNull();
  });

  it("presse-papiers indisponible : même message d'échec", async () => {
    Reflect.deleteProperty(navigator, "clipboard");
    rendre(deuxBlocs);
    await act(async () => {
      fireEvent.click(screen.getAllByRole("button", { name: /Copier/ })[0]);
    });
    expect(screen.getAllByRole("status").some((s) => s.textContent === TEXTES_REPONSE.copieImpossible)).toBe(true);
  });

  it("dans la zone des messages : un seul toast partagé, annoncé une fois", async () => {
    window.scrollTo = vi.fn();
    render(
      <ZoneMessages>
        <ContenuMarkdown texte={deuxBlocs} />
        <ContenuMarkdown texte={"```\nautre\n```"} />
      </ZoneMessages>,
    );
    expect(screen.getAllByRole("status")).toHaveLength(1);
    await act(async () => {
      fireEvent.click(screen.getAllByRole("button", { name: /Copier/ })[2]);
    });
    expect(ecrire).toHaveBeenCalledWith("autre");
    expect(screen.getAllByRole("status")[0].textContent).toBe(TEXTES_REPONSE.codeCopie);
  });

  it("le toast disparaît après 4 s", async () => {
    vi.useFakeTimers();
    rendre("```\nx\n```");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /Copier/ }));
    });
    expect(screen.getByText(TEXTES_REPONSE.codeCopie)).toBeTruthy();
    await act(async () => {
      vi.advanceTimersByTime(4100);
    });
    expect(screen.queryByText(TEXTES_REPONSE.codeCopie)).toBeNull();
  });
});
