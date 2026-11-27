import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { reinitialiserEnvoi } from "@/lib/sessions/envoi";

const listerMessages = vi.fn();
vi.mock("@/lib/sessions/api", () => ({
  creerSession: vi.fn(),
  envoyerQuestion: vi.fn(),
  listerMessages: (...a: unknown[]) => listerMessages(...a),
}));

import type { MessageSession } from "@/lib/sessions/api";
import { VueSession } from "@/components/chat/vue-session";
import { Citation } from "@/components/sources/citation";
import { ContextePanneau, ContexteSourcesReponse, FournisseurPanneau } from "@/components/sources/contexte-sources";
import { SourcesDeCours } from "@/components/sources/sources-de-cours";
import { TEXTES_SOURCES } from "@/lib/messages";
import type { SourceAffichee } from "@/lib/sources/presentation";

const A = "00000000-0000-4000-8000-00000000000a";
const src = (ordre: number, titre: string, page: string | null = "p. 1", extra: Partial<SourceAffichee> = {}): SourceAffichee => ({
  id: `00000000-0000-4000-8000-0000000002${String(ordre).padStart(2, "0")}`,
  ordre,
  type: "cours",
  titre,
  page_ou_section: page,
  extrait: `Extrait ${titre}.`,
  partiel: false,
  matiere: "Réseaux",
  ...extra,
});
const S1 = src(1, "Réseaux_informatiques.pdf", "p. 12");
const S2 = src(2, "Cours_TCP.pdf", "p. 8");

function historique(contenu: string, sources: SourceAffichee[]) {
  const m = { id: "00000000-0000-4000-8000-0000000000f1", role: "assistant", contenu, statut: "ok", issue: "ok", sources, cree_le: "2026-11-13T10:00:00Z" };
  const q = { id: "00000000-0000-4000-8000-0000000000e1", role: "utilisateur", contenu: "Q ?", statut: "ok", cree_le: "2026-11-13T10:00:00Z" };
  listerMessages.mockResolvedValue({ items: [q, m] as unknown as MessageSession[] });
  render(<VueSession sessionId={A} />);
  return screen.findByRole("region", { name: "Conversation" });
}
const citations = (zone: HTMLElement) => within(zone).queryAllByRole("button", { name: /^Source \d+ :/ });
const titrePanneau = () => within(screen.getByRole("dialog")).getByRole("heading", { level: 2 }).textContent;

function largeur(px: number) {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: (requete: string) => {
      const min = /min-width:\s*(\d+)px/.exec(requete);
      return { matches: min ? px >= Number(min[1]) : false, media: requete, addEventListener: () => {}, removeEventListener: () => {} };
    },
  });
}

beforeEach(() => {
  listerMessages.mockReset();
  reinitialiserEnvoi();
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  window.localStorage.clear();
  largeur(1000);
});
afterEach(() => {
  cleanup();
  reinitialiserEnvoi();
  Reflect.deleteProperty(window, "matchMedia");
  document.body.removeAttribute("inert");
});

async function ouvrirCitation(contenu: string, sources: SourceAffichee[]) {
  const zone = await historique(contenu, sources);
  const c = citations(zone)[0];
  c.focus();
  fireEvent.click(c);
  return { zone, c, dialogue: screen.getByRole("dialog") };
}

describe("revue 3.9 : poignée, inert, Échap, flèches, focus, titre", () => {
  it("poignée : un appui bascule une seule fois (clic de souris ignoré), le clavier bascule, la capture reste sur la zone", async () => {
    largeur(600);
    const capture = vi.fn();
    Object.defineProperty(Element.prototype, "setPointerCapture", { configurable: true, writable: true, value: capture });
    try {
      const { dialogue } = await ouvrirCitation("A [1].", [S1]);
      const poignee = within(dialogue).getByTestId("poignee");
      fireEvent.pointerDown(poignee, { clientY: 100, pointerId: 1 });
      expect((capture.mock.contexts[0] as HTMLElement).getAttribute("data-testid")).toBe("zone-poignee");
      fireEvent.pointerUp(poignee, { clientY: 100, pointerId: 1 });
      fireEvent.click(poignee, { detail: 1 });
      expect(dialogue.hasAttribute("data-etendu")).toBe(true);
      fireEvent.click(poignee, { detail: 0 });
      expect(dialogue.hasAttribute("data-etendu")).toBe(false);
    } finally {
      Reflect.deleteProperty(Element.prototype, "setPointerCapture");
    }
  });

  it("feuille : le reste de la page devient inert puis est rétabli ; le volet n'est ni modal ni inert", async () => {
    largeur(600);
    const { zone, dialogue } = await ouvrirCitation("A [1].", [S1]);
    const racine = zone.closest("body > div") as HTMLElement;
    expect(dialogue.getAttribute("aria-modal")).toBe("true");
    expect(racine.hasAttribute("inert")).toBe(true);
    expect(dialogue.closest("body > div")?.hasAttribute("inert")).toBe(false);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(racine.hasAttribute("inert")).toBe(false);
    cleanup();
    largeur(1000);
    const volet = await ouvrirCitation("A [1].", [S1]);
    expect(volet.dialogue.getAttribute("aria-modal")).toBeNull();
    expect(volet.zone.closest("body > div")?.hasAttribute("inert")).toBe(false);
  });

  it("Échap : un seul niveau ; ignoré pour une composition IME, un événement déjà traité et un menu qui le gère", async () => {
    await ouvrirCitation("A [1].", [S1]);
    fireEvent.keyDown(document, { key: "Escape", isComposing: true });
    expect(screen.getByRole("dialog")).toBeTruthy();

    const traite = (e: KeyboardEvent) => e.preventDefault();
    document.addEventListener("keydown", traite, true);
    fireEvent.keyDown(document, { key: "Escape" });
    document.removeEventListener("keydown", traite, true);
    expect(screen.getByRole("dialog")).toBeTruthy();

    // Menu ouvert (couche la plus récente) : comme `MenuProfil`, il consomme Échap.
    const menu = render(
      <div onKeyDown={(e) => e.key === "Escape" && (e.stopPropagation(), e.preventDefault())}>
        <input aria-label="menu simulé" />
      </div>,
    );
    fireEvent.keyDown(menu.getByLabelText("menu simulé"), { key: "Escape" });
    expect(screen.getByRole("dialog")).toBeTruthy();
    menu.unmount();

    // Compositeur focalisé : un Échap ferme le panneau (événement consommé) ; le suivant n'est plus consommé.
    const champ = screen.getByRole("textbox", { name: "Votre question" });
    champ.focus();
    expect(fireEvent.keyDown(champ, { key: "Escape" })).toBe(false);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(fireEvent.keyDown(champ, { key: "Escape" })).toBe(true);
  });

  it("flèches : sans effet dans un champ éditable du panneau ou hors du panneau", async () => {
    const { dialogue } = await ouvrirCitation("A [1]. B [2].", [S1, S2]);
    const champ = document.createElement("input");
    dialogue.appendChild(champ);
    champ.focus();
    fireEvent.keyDown(champ, { key: "ArrowRight" });
    expect(titrePanneau()).toBe("Réseaux_informatiques.pdf");
    fireEvent.keyDown(screen.getByRole("textbox", { name: "Votre question" }), { key: "ArrowRight" });
    expect(titrePanneau()).toBe("Réseaux_informatiques.pdf");
    fireEvent.keyDown(within(dialogue).getByRole("heading", { level: 2 }), { key: "ArrowRight" });
    expect(titrePanneau()).toBe("Cours_TCP.pdf");
  });

  it("déclencheur disparu : le focus revient au titre de la conversation", async () => {
    const { c } = await ouvrirCitation("A [1].", [S1]);
    c.remove();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(document.activeElement?.tagName).toBe("H1");
    expect(document.activeElement?.textContent).toBe("Conversation");
  });

  it("citation active identifiée par l'identifiant de la source, pas par la clé de la Réponse", () => {
    const donnees = [S1];
    render(
      <FournisseurPanneau>
        <ContextePanneau.Consumer>
          {(c) => (
            <button type="button" onClick={() => c?.ouvrir("cle-en-direct", donnees, 1, null)}>
              ouvrir
            </button>
          )}
        </ContextePanneau.Consumer>
        <ContexteSourcesReponse.Provider value={{ cle: "id-d-historique", sources: donnees }}>
          <Citation numeros={[1]} />
        </ContexteSourcesReponse.Provider>
      </FournisseurPanneau>,
    );
    fireEvent.click(screen.getByRole("button", { name: "ouvrir" }));
    expect(screen.getByRole("button", { name: /^Source 1/ }).querySelector("[data-actif]")).not.toBeNull();
  });

  it("titre vide : nom de repli pour la citation, la chip et le panneau", async () => {
    const zone = await historique("A [1].", [src(1, "", "p. 2")]);
    expect(citations(zone)[0].getAttribute("aria-label")).toBe(`Source 1 : ${TEXTES_SOURCES.documentSansTitre}, page 2`);
    expect(within(within(zone).getByTestId("sources-de-cours")).getByRole("button").textContent).toContain("Document sans titre");
    fireEvent.click(citations(zone)[0]);
    expect(titrePanneau()).toBe("Document sans titre");
  });
});

describe("revue 3.9 : re-mesure des chips", () => {
  let largeurUl = 220;
  let rappels: Array<() => void> = [];
  beforeEach(() => {
    largeurUl = 220;
    rappels = [];
    vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockImplementation(function (this: HTMLElement) {
      return this.matches("li[data-plus]") ? 80 : this.matches("li[data-chip]") ? 100 : 0;
    });
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) {
      return this.tagName === "UL" ? largeurUl : 0;
    });
    vi.stubGlobal(
      "ResizeObserver",
      class {
        constructor(cb: () => void) {
          rappels.push(cb);
        }
        observe() {}
        disconnect() {}
      },
    );
  });
  afterEach(() => vi.unstubAllGlobals());
  const liste = (n: number) => Array.from({ length: n }, (_, i) => src(i + 1, `Doc${i + 1}.pdf`));
  const nbChips = () => document.querySelectorAll("li[data-chip]").length;

  it("quand la liste de sources change", () => {
    const { rerender } = render(<SourcesDeCours cle="m" sources={liste(6)} />);
    expect(nbChips()).toBe(3);
    expect(screen.getByRole("button", { name: "+3 sources" })).toBeTruthy();
    rerender(<SourcesDeCours cle="m" sources={liste(3)} />);
    expect(nbChips()).toBe(3);
    expect(screen.queryByRole("button", { name: /^\+/ })).toBeNull();
  });

  it("au redimensionnement du conteneur", () => {
    render(<SourcesDeCours cle="m" sources={liste(6)} />);
    expect(nbChips()).toBe(3);
    largeurUl = 320; // 3 par ligne : tout tient sur 2 lignes
    act(() => rappels.forEach((r) => r()));
    expect(nbChips()).toBe(6);
    expect(screen.queryByRole("button", { name: /^\+/ })).toBeNull();
  });
});
