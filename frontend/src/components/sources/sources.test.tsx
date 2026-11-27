import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TEXTES_SOURCES } from "@/lib/messages";
import { definirDelaiAdoption, reinitialiserEnvoi } from "@/lib/sessions/envoi";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: (...a: unknown[]) => push(...a) }) }));

const creerSession = vi.fn();
const envoyerQuestion = vi.fn();
const listerMessages = vi.fn();
vi.mock("@/lib/sessions/api", () => ({
  creerSession: (...a: unknown[]) => creerSession(...a),
  envoyerQuestion: (...a: unknown[]) => envoyerQuestion(...a),
  listerMessages: (...a: unknown[]) => listerMessages(...a),
}));

import type { MessageSession } from "@/lib/sessions/api";
import { AccueilConnecte } from "@/components/chat/accueil-connecte";
import { VueSession } from "@/components/chat/vue-session";

const A = "00000000-0000-4000-8000-00000000000a";
const MSG = "00000000-0000-4000-8000-0000000000f1";
const tick = (ms = 10) => act(() => new Promise<void>((r) => setTimeout(r, ms)));

interface Src {
  id?: string;
  ordre: number;
  type?: "cours" | "visuel" | "web";
  titre: string;
  page_ou_section?: string | null;
  extrait?: string | null;
  partiel?: boolean;
  matiere?: string | null;
}
const src = (s: Src) => ({
  id: s.id ?? `00000000-0000-4000-8000-0000000001${String(s.ordre).padStart(2, "0")}`,
  type: "cours",
  partiel: false,
  etat: "disponible",
  image_disponible: false,
  matiere: "Réseaux",
  extrait: `Extrait de ${s.titre}.`,
  ...s,
});
const S1 = src({ ordre: 1, titre: "Réseaux_informatiques.pdf", page_ou_section: "p. 12", extrait: "TCP est fiable." });
const S2 = src({ ordre: 2, titre: "Cours_TCP.pdf", page_ou_section: "p. 8", matiere: "Systèmes" });

function reponse(contenu: string, sources: unknown[], statut = "ok", issue = "ok"): MessageSession {
  return { id: MSG, role: "assistant", contenu, statut, issue, sources, cree_le: "2026-11-13T10:00:00Z" } as unknown as MessageSession;
}
const question: MessageSession = { id: "00000000-0000-4000-8000-0000000000e1", role: "utilisateur", contenu: "Q ?", statut: "ok", cree_le: "2026-11-13T10:00:00Z" } as MessageSession;

async function afficher(m: MessageSession) {
  listerMessages.mockResolvedValue({ items: [question, m] });
  render(<VueSession sessionId={A} />);
  return screen.findByRole("region", { name: "Conversation" });
}

function largeur(px: number, reduit = false) {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: (requete: string) => {
      const min = /min-width:\s*(\d+)px/.exec(requete);
      return {
        matches: min ? px >= Number(min[1]) : reduit && requete.includes("prefers-reduced-motion"),
        media: requete,
        addEventListener: () => {},
        removeEventListener: () => {},
      };
    },
  });
}

beforeEach(() => {
  listerMessages.mockReset();
  creerSession.mockReset();
  envoyerQuestion.mockReset();
  push.mockReset();
  reinitialiserEnvoi();
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  window.localStorage.clear();
  largeur(1000);
});
afterEach(() => {
  cleanup();
  reinitialiserEnvoi();
  Reflect.deleteProperty(window, "matchMedia");
  document.documentElement.removeAttribute("data-panneau-extrait");
});

const citations = (zone: HTMLElement) => within(zone).queryAllByRole("button", { name: /^Source \d+ :/ });

describe("citations [n]", () => {
  it("regroupe les citations adjacentes en un bouton nommé, retire les marqueurs inconnus et garde [0, 1] et [2024]", async () => {
    const zone = await afficher(reponse("TCP est fiable [1][2]. Autre [9] fait. Voir [0, 1] et [2024].", [S1, S2]));
    const boutons = citations(zone);
    expect(boutons).toHaveLength(1); // « [1][2] » = un seul bouton qui ouvre la première
    expect(boutons[0].getAttribute("aria-label")).toBe("Source 1 : Réseaux_informatiques.pdf, page 12");
    expect(boutons[0].textContent).toBe("12");
    const texte = within(zone).getAllByRole("article")[1].textContent ?? "";
    expect(texte).not.toContain("[9]");
    expect(texte).toContain("[0, 1]");
    expect(texte).toContain("[2024]");
    expect(texte).toContain("Autre fait.");
    fireEvent.click(boutons[0]);
    expect(screen.getByRole("dialog", { name: "Réseaux_informatiques.pdf" })).toBeTruthy();
  });

  it("accepte les variantes [1, 2] et conserve la numérotation de `ordre` avec des trous", async () => {
    const zone = await afficher(
      reponse("A [3]. B [1, 5].", [S1, src({ ordre: 3, titre: "Doc3.pdf", page_ou_section: null }), src({ ordre: 5, titre: "Doc5.pdf", page_ou_section: "p. 2" })]),
    );
    const noms = citations(zone).map((b) => b.getAttribute("aria-label"));
    expect(noms).toEqual(["Source 3 : Doc3.pdf", "Source 1 : Réseaux_informatiques.pdf, page 12"]); // sans « page » si inconnue
    expect(within(zone).getByRole("button", { name: "Source 3 : Doc3.pdf" }).textContent).toBe("3");
  });

  it("laisse un marqueur collé à un mot ou suivi de ( ou : en texte", async () => {
    const zone = await afficher(reponse("tab[1] et [1](https://exemple.fr) et [1]: x", [S1]));
    expect(citations(zone)).toHaveLength(0);
    expect(zone.textContent).toContain("tab[1]");
  });

  it("n'ajoute aucun groupe ni titre vide pour une réponse sans source", async () => {
    const zone = await afficher(reponse("Une réponse [1].", []));
    expect(within(zone).queryByTestId("sources-de-cours")).toBeNull();
    expect(within(zone).queryByRole("list", { name: TEXTES_SOURCES.groupeCours })).toBeNull();
    expect(zone.textContent).not.toContain("[1]");
    expect(screen.queryByText(TEXTES_SOURCES.groupeCours)).toBeNull();
  });

  it("n'affiche ni chip ni citation pour AUCUNE_SOURCE_FIABLE", async () => {
    const zone = await afficher(reponse("", [], "ok", "AUCUNE_SOURCE_FIABLE"));
    expect(within(zone).queryByTestId("sources-de-cours")).toBeNull();
    expect(citations(zone)).toHaveLength(0);
  });

  it("marque la citation active en accent quand le panneau est ouvert sur sa source", async () => {
    const zone = await afficher(reponse("A [1]. B [2].", [S1, S2]));
    const [c1, c2] = citations(zone);
    fireEvent.click(c1);
    expect(c1.querySelector("[data-actif]")).not.toBeNull();
    expect(c2.querySelector("[data-actif]")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: TEXTES_SOURCES.suivante }));
    expect(c1.querySelector("[data-actif]")).toBeNull();
    expect(c2.querySelector("[data-actif]")).not.toBeNull();
  });
});

describe("chips de sources", () => {
  it("affiche le groupe « Sources de cours » en liste sémantique avec nom tronqué au milieu et page", async () => {
    const zone = await afficher(
      reponse("A [1].", [S1, src({ ordre: 2, titre: "Sans_page_connue.pdf", page_ou_section: null })]),
    );
    const liste = within(zone).getByRole("list", { name: "Sources de cours" });
    const items = within(liste).getAllByRole("listitem");
    expect(items).toHaveLength(2);
    const nom = within(items[0]).getByTestId("nom-chip");
    expect(nom.children).toHaveLength(2);
    expect(nom.children[0].className).toContain("truncate");
    expect(nom.children[1].textContent).toBe("ques.pdf");
    expect(nom.textContent).toBe("Réseaux_informatiques.pdf");
    expect(items[0].textContent).toContain("p. 12");
    const sans = items[1].textContent ?? "";
    expect(sans).toBe("Sans_page_connue.pdf");
    expect(sans).not.toMatch(/p\. ?[?0]/);
  });

  it("affiche la variante « Description générée » (icône et libellé) pour un passage visuel", async () => {
    const zone = await afficher(reponse("A [1].", [src({ ordre: 1, type: "visuel", titre: "Schema.pdf", page_ou_section: "p. 4", extrait: "Un schéma." })]));
    const chip = within(zone).getByTestId("description-generee");
    expect(chip.textContent).toBe("Description générée");
    expect(chip.querySelector("svg")).not.toBeNull();
  });

  it("échappe le nom du document (texte, jamais HTML)", async () => {
    const nom = "<img src=x onerror=alert(1)>.pdf";
    const zone = await afficher(reponse("A [1].", [src({ ordre: 1, titre: nom, page_ou_section: "p. 1" })]));
    expect(zone.querySelector("img")).toBeNull();
    expect(within(zone).getByTestId("nom-chip").textContent).toBe(nom);
    fireEvent.click(within(zone).getAllByRole("button", { name: /^Source 1/ })[0]);
    const dialogue = screen.getByRole("dialog");
    expect(dialogue.querySelector("img")).toBeNull();
    expect(within(dialogue).getByRole("heading", { level: 2 }).textContent).toBe(nom);
  });

  it("replie au-delà de 2 lignes avec « +N sources » qui déplie le reste", async () => {
    const proto = HTMLElement.prototype;
    vi.spyOn(proto, "offsetWidth", "get").mockImplementation(function (this: HTMLElement) {
      return this.matches("li[data-plus]") ? 80 : this.matches("li[data-chip]") ? 100 : 0;
    });
    vi.spyOn(proto, "clientWidth", "get").mockImplementation(function (this: HTMLElement) {
      return this.tagName === "UL" ? 220 : 0;
    });
    const six = [1, 2, 3, 4, 5, 6].map((n) => src({ ordre: n, titre: `Doc${n}.pdf`, page_ou_section: `p. ${n}` }));
    const zone = await afficher(reponse("A [1].", six));
    const liste = within(zone).getByRole("list", { name: "Sources de cours" });
    expect(within(liste).getAllByRole("listitem").filter((li) => li.hasAttribute("data-chip"))).toHaveLength(3);
    const plus = within(liste).getByRole("button", { name: "+3 sources" });
    expect(plus.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(plus);
    expect(within(liste).getAllByRole("listitem").filter((li) => li.hasAttribute("data-chip"))).toHaveLength(6);
    expect(within(liste).getByRole("button", { name: TEXTES_SOURCES.moinsDeSources }).getAttribute("aria-expanded")).toBe("true");
  });

  it("n'affiche pas « +N sources » quand tout tient sur 2 lignes", async () => {
    const zone = await afficher(reponse("A [1].", [S1, S2]));
    expect(within(zone).queryByRole("button", { name: /^\+\d/ })).toBeNull();
  });
});

describe("panneau d'extrait", () => {
  const ouvrir = async (m: MessageSession, nomChip = /Réseaux_informatiques/) => {
    await afficher(m);
    fireEvent.click(within(screen.getByTestId("sources-de-cours")).getByRole("button", { name: nomChip }));
    return screen.getByRole("dialog");
  };

  it("affiche nom, Matière, page, Extrait surligné, mention de non-téléchargement, sans téléchargement ni aperçu", async () => {
    const d = await ouvrir(reponse("A [1].", [S1, S2]));
    expect(within(d).getByRole("heading", { level: 2 }).textContent).toBe("Réseaux_informatiques.pdf");
    expect(d.textContent).toContain("Réseaux");
    expect(d.textContent).toContain("Page 12");
    expect(within(d).getByText(TEXTES_SOURCES.extraitUtilise)).toBeTruthy();
    const surligne = within(d).getByTestId("extrait-surligne");
    expect(surligne.textContent).toBe("TCP est fiable.");
    expect(surligne.className).toContain("bg-accent-soft");
    expect(surligne.className).toContain("decoration-accent-vis");
    expect(surligne.className).toContain("decoration-2");
    expect(within(d).getByText("Le document original n'est pas téléchargeable.")).toBeTruthy();
    expect(within(d).queryByText(/télécharger$/i)).toBeNull();
    expect(d.querySelector("a[download], img, iframe, embed, object")).toBeNull();
    expect(within(d).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).not.toContain("Télécharger");
    expect(within(d).getByTestId("emplacement-image-page")).toBeTruthy(); // story 3.10
    expect(within(d).queryByText(TEXTES_SOURCES.extraitPartiel)).toBeNull();
  });

  it("Extrait partiel : « … » aux extrémités et mention", async () => {
    const d = await ouvrir(reponse("A [1].", [src({ ordre: 1, titre: "Doc.pdf", page_ou_section: "p. 2", extrait: "Un morceau.", partiel: true })]), /Doc\.pdf/);
    expect(within(d).getByTestId("extrait").textContent).toBe("… Un morceau. …");
    expect(within(d).getByText("Extrait partiel du document.")).toBeTruthy();
  });

  it("page inconnue : « Page non disponible pour ce format. »", async () => {
    const d = await ouvrir(reponse("A [1].", [src({ ordre: 1, titre: "Doc.pdf", page_ou_section: null })]), /Doc\.pdf/);
    expect(within(d).getByText("Page non disponible pour ce format.")).toBeTruthy();
    expect(d.textContent).not.toMatch(/Page 0|p\. \?/);
  });

  it("passage visuel : description générée, sans guillemets ni surlignage d'extrait exact", async () => {
    const d = await ouvrir(
      reponse("A [1].", [src({ ordre: 1, type: "visuel", titre: "Schema.pdf", page_ou_section: "p. 4", extrait: "Un schéma de routage." })]),
      /Schema\.pdf/,
    );
    expect(within(d).getByText("Description générée à partir d'une page visuelle")).toBeTruthy();
    const texte = within(d).getByTestId("description-page");
    expect(texte.textContent).toBe("Un schéma de routage.");
    expect(texte.textContent).not.toMatch(/["«»“”]/);
    expect(texte.className).toContain("border-dashed");
    expect(texte.className).toContain("bg-surface");
    expect(within(d).queryByTestId("extrait-surligne")).toBeNull();
    expect(within(d).queryByText(TEXTES_SOURCES.extraitUtilise)).toBeNull();
  });

  it("sans extrait : « Extrait indisponible. » avec nom et page figés", async () => {
    const d = await ouvrir(reponse("A [1].", [src({ ordre: 1, titre: "Doc.pdf", page_ou_section: "p. 7", extrait: null })]), /Doc\.pdf/);
    expect(within(d).getByText("Extrait indisponible.")).toBeTruthy();
    expect(within(d).getByRole("heading", { level: 2 }).textContent).toBe("Doc.pdf");
    expect(d.textContent).toContain("Page 7");
    expect(within(d).queryByTestId("extrait-surligne")).toBeNull();
  });

  it("Précédent/Suivant par boutons et par flèches parcourent les sources dans l'ordre", async () => {
    const d = await ouvrir(reponse("A [1].", [S1, S2]));
    const titre = () => within(screen.getByRole("dialog")).getByRole("heading", { level: 2 }).textContent;
    const precedent = within(d).getByRole("button", { name: "Source précédente" });
    const suivant = within(d).getByRole("button", { name: "Source suivante" });
    expect(precedent.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(suivant);
    expect(titre()).toBe("Cours_TCP.pdf");
    expect(d.textContent).toContain("Systèmes");
    expect(suivant.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(suivant); // fin de liste : sans effet
    expect(titre()).toBe("Cours_TCP.pdf");
    fireEvent.keyDown(within(d).getByRole("heading", { level: 2 }), { key: "ArrowLeft" });
    expect(titre()).toBe("Réseaux_informatiques.pdf");
    fireEvent.keyDown(within(d).getByRole("heading", { level: 2 }), { key: "ArrowRight" });
    expect(titre()).toBe("Cours_TCP.pdf");
  });

  it("ignore les flèches pendant la saisie de la question", async () => {
    const d = await ouvrir(reponse("A [1].", [S1, S2]));
    const champ = screen.getByRole("textbox", { name: "Votre question" });
    fireEvent.keyDown(champ, { key: "ArrowRight" });
    expect(within(d).getByRole("heading", { level: 2 }).textContent).toBe("Réseaux_informatiques.pdf");
  });

  it("focus : entre dans le panneau, Échap ferme, le focus revient au déclencheur", async () => {
    const zone = await afficher(reponse("A [1].", [S1, S2]));
    const chip = within(within(zone).getByTestId("sources-de-cours")).getByRole("button", { name: /Réseaux_informatiques/ });
    chip.focus();
    fireEvent.click(chip);
    const d = screen.getByRole("dialog");
    expect(d.contains(document.activeElement)).toBe(true);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(chip);
  });

  it("le bouton Fermer ferme le panneau", async () => {
    const d = await ouvrir(reponse("A [1].", [S1]));
    fireEvent.click(within(d).getByRole("button", { name: TEXTES_SOURCES.fermer }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("un seul panneau à la fois : ouvrir une autre source le remplace", async () => {
    const zone = await afficher(reponse("A [1]. B [2].", [S1, S2]));
    fireEvent.click(citations(zone)[0]);
    fireEvent.click(citations(zone)[1]);
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("Cours_TCP.pdf");
  });

  describe("trois largeurs", () => {
    it("sous 821 px : feuille du bas de 70 % extensible à 92 %, poignée, voile, focus piégé", async () => {
      largeur(600);
      const d = await ouvrir(reponse("A [1].", [S1, S2]));
      expect(d.getAttribute("data-mode")).toBe("feuille");
      expect(d.getAttribute("aria-modal")).toBe("true");
      expect(d.className).toContain("h-[70dvh]");
      expect(screen.getByTestId("voile-extrait")).toBeTruthy();
      const poignee = within(d).getByTestId("poignee");
      expect(poignee.querySelector("span")?.className).toContain("h-1");
      expect(poignee.querySelector("span")?.className).toContain("w-9");
      fireEvent.click(poignee);
      expect(d.className).toContain("h-[92dvh]");
      expect(poignee.getAttribute("aria-expanded")).toBe("true");
      // Focus piégé : Tab depuis le dernier élément revient au premier ; Maj+Tab depuis le premier va au dernier.
      const fermer = within(d).getByRole("button", { name: TEXTES_SOURCES.fermer });
      fermer.focus();
      fireEvent.keyDown(document, { key: "Tab" });
      expect(document.activeElement).toBe(poignee);
      fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
      expect(document.activeElement).toBe(fermer);
      expect(document.documentElement.hasAttribute("data-panneau-extrait")).toBe(false);
    });

    it("feuille : un appui sur le voile, Échap ou un glissement vers le bas la ferment", async () => {
      largeur(600);
      await ouvrir(reponse("A [1].", [S1]));
      fireEvent.click(screen.getByTestId("voile-extrait"));
      expect(screen.queryByRole("dialog")).toBeNull();

      fireEvent.click(screen.getAllByRole("button", { name: /Réseaux_informatiques/ })[0]);
      fireEvent.keyDown(document, { key: "Escape" });
      expect(screen.queryByRole("dialog")).toBeNull();

      fireEvent.click(screen.getAllByRole("button", { name: /Réseaux_informatiques/ })[0]);
      const zone = screen.getByTestId("zone-poignee");
      fireEvent.pointerDown(zone, { clientY: 100, pointerId: 1 });
      fireEvent.pointerMove(zone, { clientY: 140, pointerId: 1 });
      expect(screen.getByRole("dialog")).toBeTruthy(); // pas assez loin
      fireEvent.pointerUp(zone, { clientY: 140, pointerId: 1 });
      expect(screen.getByRole("dialog")).toBeTruthy();
      fireEvent.pointerDown(zone, { clientY: 100, pointerId: 1 });
      fireEvent.pointerMove(zone, { clientY: 260, pointerId: 1 });
      fireEvent.pointerUp(zone, { clientY: 260, pointerId: 1 });
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    it("feuille : un glissement vers le haut l'agrandit", async () => {
      largeur(600);
      const d = await ouvrir(reponse("A [1].", [S1]));
      const zone = screen.getByTestId("zone-poignee");
      fireEvent.pointerDown(zone, { clientY: 300, pointerId: 1 });
      fireEvent.pointerMove(zone, { clientY: 200, pointerId: 1 });
      fireEvent.pointerUp(zone, { clientY: 200, pointerId: 1 });
      expect(d.className).toContain("h-[92dvh]");
    });

    it("de 821 à 1239 px : volet superposé de 400 px sans voile, fermé par Échap", async () => {
      largeur(1000);
      const d = await ouvrir(reponse("A [1].", [S1]));
      expect(d.getAttribute("data-mode")).toBe("volet");
      expect(d.className).toContain("w-panel");
      expect(d.getAttribute("aria-modal")).toBeNull();
      expect(screen.queryByTestId("voile-extrait")).toBeNull();
      expect(screen.queryByTestId("poignee")).toBeNull();
      expect(document.documentElement.hasAttribute("data-panneau-extrait")).toBe(false);
      fireEvent.keyDown(document, { key: "Escape" });
      expect(screen.queryByRole("dialog")).toBeNull();
    });

    it("dès 1240 px : panneau latéral qui pousse la colonne de lecture (attribut retiré à la fermeture)", async () => {
      largeur(1300);
      const d = await ouvrir(reponse("A [1].", [S1]));
      expect(d.getAttribute("data-mode")).toBe("pousse");
      expect(screen.queryByTestId("voile-extrait")).toBeNull();
      expect(document.documentElement.hasAttribute("data-panneau-extrait")).toBe(true);
      fireEvent.click(within(d).getByRole("button", { name: TEXTES_SOURCES.fermer }));
      expect(document.documentElement.hasAttribute("data-panneau-extrait")).toBe(false);
    });
  });
});

describe("en direct", () => {
  const evenement = (ctrl: ReadableStreamDefaultController<Uint8Array>) => (nom: string, donnees: unknown) =>
    act(async () => {
      ctrl.enqueue(new TextEncoder().encode(`event: ${nom}\ndata: ${JSON.stringify(donnees)}\n\n`));
      await tick(0);
    });

  it("masque les marqueurs bruts pendant la génération, puis citations et chips à la fin seulement", async () => {
    definirDelaiAdoption(60000);
    let ctrl!: ReadableStreamDefaultController<Uint8Array>;
    const flux = new ReadableStream<Uint8Array>({ start: (c) => void (ctrl = c) });
    const envoyer = evenement(ctrl);
    creerSession.mockResolvedValue({ id: A, titre: null, cree_le: "2026-11-13T10:00:00Z" });
    envoyerQuestion.mockResolvedValue(flux);
    const accueil = render(<AccueilConnecte />);
    fireEvent.change(screen.getByRole("textbox", { name: "Votre question" }), { target: { value: "Qu'est-ce que TCP ?" } });
    fireEvent.click(screen.getByRole("button", { name: "Envoyer la question" }));
    await waitFor(() => expect(push).toHaveBeenCalled());
    accueil.unmount();
    render(<VueSession sessionId={A} />);

    await envoyer("jeton", { texte: "TCP est fiable [1, 2]. Inconnu [9]. Fin [" });
    await act(async () => {
      await tick(150);
    });
    const article = () => screen.getAllByRole("article").at(-1) as HTMLElement;
    await waitFor(() => expect(article().textContent).toContain("TCP est fiable"));
    expect(article().textContent).not.toMatch(/\[|\d/);
    expect(screen.queryByTestId("sources-de-cours")).toBeNull();

    // `sources` arrive : citations actives, marqueur inconnu retiré, toujours aucune chip (génération en cours).
    await envoyer("sources", { message_id: MSG, cours: [S1, S2], web: [] });
    await act(async () => {
      await tick(150);
    });
    await waitFor(() => expect(citations(article())).toHaveLength(1));
    expect(article().textContent).not.toContain("[9]");
    expect(screen.queryByTestId("sources-de-cours")).toBeNull();

    // Jetons APRÈS `sources` : un marqueur incomplet reste masqué tant que la génération dure.
    await envoyer("jeton", { texte: " Suite [1" });
    await act(async () => {
      await tick(150);
    });
    await waitFor(() => expect(article().textContent).toContain("Suite"));
    expect(article().textContent).not.toMatch(/\[1?$/);

    await envoyer("fin", { message_id: MSG, statut: "ok", decision: "cours", issue: "ok", web_non_consulte: false, sujet_sensible: false });
    await waitFor(() => expect(screen.getByTestId("sources-de-cours")).toBeTruthy());
    expect(within(screen.getByTestId("sources-de-cours")).getAllByRole("listitem")).toHaveLength(2);
    fireEvent.click(citations(article())[0]);
    expect(screen.getByRole("dialog", { name: "Réseaux_informatiques.pdf" })).toBeTruthy();
  });

  it("sans événement `sources`, les marqueurs de la réponse terminée sont retirés et aucune chip n'apparaît", async () => {
    definirDelaiAdoption(60000);
    let ctrl!: ReadableStreamDefaultController<Uint8Array>;
    const flux = new ReadableStream<Uint8Array>({ start: (c) => void (ctrl = c) });
    const envoyer = evenement(ctrl);
    creerSession.mockResolvedValue({ id: A, titre: null, cree_le: "2026-11-13T10:00:00Z" });
    envoyerQuestion.mockResolvedValue(flux);
    const accueil = render(<AccueilConnecte />);
    fireEvent.change(screen.getByRole("textbox", { name: "Votre question" }), { target: { value: "Q ?" } });
    fireEvent.click(screen.getByRole("button", { name: "Envoyer la question" }));
    await waitFor(() => expect(push).toHaveBeenCalled());
    accueil.unmount();
    render(<VueSession sessionId={A} />);
    await envoyer("jeton", { texte: "Réponse [3]." });
    await envoyer("fin", { message_id: MSG, statut: "ok", decision: "cours", issue: "ok", web_non_consulte: false, sujet_sensible: false });
    await waitFor(() => expect(screen.getAllByRole("article").at(-1)?.textContent).toBe("Réponse."));
    expect(screen.queryByTestId("sources-de-cours")).toBeNull();
  });
});
