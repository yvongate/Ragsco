import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TEXTES_SOURCES } from "@/lib/messages";
import { estDocumentSupprime, indexNavigable, nomAccessibleSource } from "@/lib/sources/presentation";
import { reinitialiserEnvoi } from "@/lib/sessions/envoi";

// Story 3.14 : Source « document supprimé » (chip désactivée, note sans panneau, nom échappé et accessible, navigation).

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));

const listerMessages = vi.fn();
vi.mock("@/lib/sessions/api", () => ({
  creerSession: vi.fn(),
  envoyerQuestion: vi.fn(),
  listerMessages: (...a: unknown[]) => listerMessages(...a),
}));

import type { MessageSession } from "@/lib/sessions/api";
import { VueSession } from "@/components/chat/vue-session";

const A = "00000000-0000-4000-8000-00000000000a";
const MSG = "00000000-0000-4000-8000-0000000000f1";

interface Src {
  ordre: number;
  titre: string;
  type?: "cours" | "visuel" | "web";
  page_ou_section?: string | null;
  extrait?: string | null;
  etat?: "disponible" | "document_supprime";
  matiere?: string | null;
}
const src = (s: Src) => ({
  id: `00000000-0000-4000-8000-0000000001${String(s.ordre).padStart(2, "0")}`,
  type: "cours",
  partiel: false,
  etat: "disponible",
  image_disponible: false,
  matiere: "Réseaux",
  extrait: `Extrait de ${s.titre}.`,
  ...s,
});
const supprimee = (ordre: number, titre: string) =>
  src({ ordre, titre, page_ou_section: "p. 3", etat: "document_supprime", extrait: null, matiere: null });

const S1 = src({ ordre: 1, titre: "Reseaux.pdf", page_ou_section: "p. 12", extrait: "TCP est fiable." });
const S2 = supprimee(2, "Cours_supprime.pdf");
const S3 = src({ ordre: 3, titre: "Routage.pdf", page_ou_section: "p. 8", extrait: "OSPF calcule des chemins." });

const question = { id: "00000000-0000-4000-8000-0000000000e1", role: "utilisateur", contenu: "Q ?", statut: "ok", cree_le: "2026-11-13T10:00:00Z" } as MessageSession;
const reponse = (contenu: string, sources: unknown[]) =>
  ({ id: MSG, role: "assistant", contenu, statut: "ok", issue: "ok", sources, cree_le: "2026-11-13T10:00:00Z" }) as unknown as MessageSession;

async function afficher(m: MessageSession) {
  listerMessages.mockResolvedValue({ items: [question, m] });
  render(<VueSession sessionId={A} />);
  return screen.findByRole("region", { name: "Conversation" });
}

beforeEach(() => {
  listerMessages.mockReset();
  reinitialiserEnvoi();
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  window.localStorage.clear();
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: (requete: string) => {
      const min = /min-width:\s*(\d+)px/.exec(requete);
      return { matches: min ? 1000 >= Number(min[1]) : false, media: requete, addEventListener: () => {}, removeEventListener: () => {} };
    },
  });
});
afterEach(() => {
  cleanup();
  reinitialiserEnvoi();
  Reflect.deleteProperty(window, "matchMedia");
  document.documentElement.removeAttribute("data-panneau-extrait");
});

describe("chip « document supprimé »", () => {
  it("est désactivée (aria-disabled), avec icône, nom visible et libellé « Document supprimé »", async () => {
    const zone = await afficher(reponse("A [1] B [2].", [S1, S2]));
    const chip = within(zone).getByTestId("source-chip-course-deleted");
    expect(chip.getAttribute("aria-disabled")).toBe("true");
    expect((chip as HTMLButtonElement).disabled).toBe(false); // jamais `disabled` : elle garde le focus
    expect(chip.getAttribute("aria-haspopup")).toBeNull();
    expect(within(chip).getByTestId("nom-chip").textContent).toBe("Cours_supprime.pdf");
    expect(within(chip).getByTestId("libelle-document-supprime").textContent).toBe("Document supprimé");
    expect(chip.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true"); // icône file-x : distinguable sans la couleur
    expect(chip.className).toContain("bg-surface");
    expect(chip.className).toContain("text-ink-muted");
    expect(chip.className).toContain("border-border");
    expect(chip.className).not.toContain("bg-accent-soft");
    expect(chip.textContent).not.toContain("p. 3"); // aucune page cliquable ni affichée
    // les autres chips gardent leur gabarit
    expect(within(zone).getAllByTestId("nom-chip")).toHaveLength(2);
  });

  it("échappe le nom du Document (texte, jamais HTML)", async () => {
    const hostile = '<img src=x onerror="alert(1)"> <b>gras</b>.pdf';
    const zone = await afficher(reponse("A [1].", [supprimee(1, hostile)]));
    const chip = within(zone).getByTestId("source-chip-course-deleted");
    expect(chip.querySelector("img")).toBeNull();
    expect(chip.querySelector("b")).toBeNull();
    expect(within(chip).getByTestId("nom-chip").textContent).toBe(hostile);
    fireEvent.click(chip);
    const note = screen.getByTestId("note-document-supprime");
    expect(note.querySelector("img")).toBeNull();
    expect(within(note).getByTestId("nom-document-supprime").textContent).toBe(hostile);
  });
});

describe("citation d'une Source « document supprimé »", () => {
  it("reste visible et nommée « Source 2 : <nom>, document supprimé »", async () => {
    const zone = await afficher(reponse("A [1] B [2].", [S1, S2]));
    const bouton = within(zone).getByRole("button", { name: "Source 2 : Cours_supprime.pdf, document supprimé" });
    expect(bouton.textContent).toBe("2");
    expect(bouton.getAttribute("aria-haspopup")).toBeNull();
    expect(nomAccessibleSource(S2 as never)).toBe("Source 2 : Cours_supprime.pdf, document supprimé");
  });
});

describe("note « document supprimé »", () => {
  it("un appui sur la chip n'ouvre aucun panneau : une note avec le nom, sans extrait, image ni lien", async () => {
    const zone = await afficher(reponse("A [2].", [S1, S2]));
    fireEvent.click(within(zone).getByTestId("source-chip-course-deleted"));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByTestId("panneau-extrait")).toBeNull();
    const note = screen.getByTestId("note-document-supprime");
    expect(note.textContent).toContain("Document supprimé");
    expect(note.textContent).toContain("Cours_supprime.pdf");
    expect(within(note).queryByTestId("extrait")).toBeNull();
    expect(within(note).queryByTestId("emplacement-image-page")).toBeNull();
    expect(within(note).queryByRole("link")).toBeNull();
    expect(within(note).queryByRole("img")).toBeNull();
    expect(note.textContent).not.toContain("p. 3");
    expect(note.textContent).not.toContain("Extrait");
  });

  it("un appui sur la citation ouvre la même note, et Fermer la note rend le focus au déclencheur", async () => {
    const zone = await afficher(reponse("A [2].", [S1, S2]));
    const citation = within(zone).getByRole("button", { name: /document supprimé/ });
    citation.focus();
    fireEvent.click(citation);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getAllByTestId("note-document-supprime")).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: TEXTES_SOURCES.fermerNote }));
    expect(screen.queryByTestId("note-document-supprime")).toBeNull();
    expect(document.activeElement).toBe(citation);
  });

  it("Échap ferme la note", async () => {
    const zone = await afficher(reponse("A [2].", [S1, S2]));
    fireEvent.click(within(zone).getByTestId("source-chip-course-deleted"));
    expect(screen.getByTestId("note-document-supprime")).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId("note-document-supprime")).toBeNull();
  });

  it("remplace le panneau ouvert sur une autre Source, sans empiler", async () => {
    const zone = await afficher(reponse("A [1] B [2].", [S1, S2]));
    fireEvent.click(within(zone).getByRole("button", { name: /Source 1 :/ }));
    expect(screen.getByRole("dialog", { name: "Reseaux.pdf" })).toBeTruthy();
    fireEvent.click(within(zone).getByTestId("source-chip-course-deleted"));
    expect(screen.queryByRole("dialog")).toBeNull(); // le panneau a disparu : un seul élément à la fois
    expect(screen.getAllByTestId("note-document-supprime")).toHaveLength(1);
    expect(screen.queryByTestId("extrait")).toBeNull();
    // et inversement : un appui sur une Source disponible remplace la note par le panneau
    fireEvent.click(within(zone).getByRole("button", { name: /Source 1 :/ }));
    expect(screen.queryByTestId("note-document-supprime")).toBeNull();
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
  });
});

describe("navigation Précédent/Suivant", () => {
  it("saute les Sources « document supprimé » et ne rend jamais leur texte", async () => {
    const zone = await afficher(reponse("A [1] B [3].", [S1, S2, S3]));
    fireEvent.click(within(zone).getByRole("button", { name: /Source 1 :/ }));
    const d = screen.getByRole("dialog");
    const titre = () => within(screen.getByRole("dialog")).getByRole("heading", { level: 2 }).textContent;
    fireEvent.click(within(d).getByRole("button", { name: "Source suivante" }));
    expect(titre()).toBe("Routage.pdf"); // la Source 2 est sautée
    expect(screen.queryByTestId("note-document-supprime")).toBeNull();
    const suivant = within(screen.getByRole("dialog")).getByRole("button", { name: "Source suivante" });
    expect(suivant.getAttribute("aria-disabled")).toBe("true");
    fireEvent.keyDown(within(screen.getByRole("dialog")).getByRole("heading", { level: 2 }), { key: "ArrowLeft" });
    expect(titre()).toBe("Reseaux.pdf");
    expect(within(screen.getByRole("dialog")).getByRole("button", { name: "Source précédente" }).getAttribute("aria-disabled")).toBe("true");
    expect(screen.getByRole("dialog").textContent).not.toContain("Cours_supprime");
  });

  it("désactive Suivant quand seules des Sources supprimées suivent", async () => {
    const zone = await afficher(reponse("A [1].", [S1, S2]));
    fireEvent.click(within(zone).getByRole("button", { name: /Source 1 :/ }));
    const d = screen.getByRole("dialog");
    expect(within(d).getByRole("button", { name: "Source suivante" }).getAttribute("aria-disabled")).toBe("true");
    fireEvent.keyDown(within(d).getByRole("heading", { level: 2 }), { key: "ArrowRight" });
    expect(within(screen.getByRole("dialog")).getByRole("heading", { level: 2 }).textContent).toBe("Reseaux.pdf");
  });
});

describe("citation groupée et notes successives", () => {
  const S4 = supprimee(4, "Autre_supprime.pdf");

  it("[2][3] ouvre la première Source non supprimée du groupe, nommée en conséquence", async () => {
    const zone = await afficher(reponse("A [2][3].", [S1, S2, S3]));
    const bouton = within(zone).getByRole("button", { name: /^Source \d+ :/ });
    expect(bouton.getAttribute("aria-label")).toBe("Source 3 : Routage.pdf, page 8");
    expect(bouton.getAttribute("aria-haspopup")).toBe("dialog");
    fireEvent.click(bouton);
    expect(screen.getByRole("dialog", { name: "Routage.pdf" })).toBeTruthy();
    expect(screen.queryByTestId("note-document-supprime")).toBeNull();
  });

  it("[2][4] (toutes supprimées) ouvre la note de la première", async () => {
    const zone = await afficher(reponse("A [2][4].", [S1, S2, S3, S4]));
    const bouton = within(zone).getByRole("button", { name: /^Source \d+ :/ });
    expect(bouton.getAttribute("aria-label")).toBe("Source 2 : Cours_supprime.pdf, document supprimé");
    fireEvent.click(bouton);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(within(screen.getByTestId("note-document-supprime")).getByTestId("nom-document-supprime").textContent).toBe("Cours_supprime.pdf");
  });

  it("passer d'une note à une autre rejoue le focus et affiche le nouveau nom, sans empiler", async () => {
    const zone = await afficher(reponse("A [2] B [4].", [S1, S2, S3, S4]));
    const chips = within(zone).getAllByTestId("source-chip-course-deleted");
    fireEvent.click(chips[0]);
    const premiere = screen.getByTestId("note-document-supprime");
    expect(document.activeElement).toBe(premiere);
    fireEvent.click(chips[1]);
    const notes = screen.getAllByTestId("note-document-supprime");
    expect(notes).toHaveLength(1);
    expect(notes[0]).not.toBe(premiere); // remontée : focus et annonce rejoués
    expect(within(notes[0]).getByTestId("nom-document-supprime").textContent).toBe("Autre_supprime.pdf");
    expect(document.activeElement).toBe(notes[0]);
  });
});

describe("état « disponible » sans extrait (distinct)", () => {
  it("garde la chip normale et « Extrait indisponible. » dans le panneau", async () => {
    const zone = await afficher(reponse("A [1].", [src({ ordre: 1, titre: "Reindexe.pdf", page_ou_section: "p. 4", extrait: null })]));
    expect(within(zone).queryByTestId("source-chip-course-deleted")).toBeNull();
    fireEvent.click(within(zone).getByRole("button", { name: /Source 1 :/ }));
    const d = screen.getByRole("dialog");
    expect(d.textContent).toContain("Extrait indisponible.");
    expect(d.textContent).not.toContain("Document supprimé");
    expect(screen.queryByTestId("note-document-supprime")).toBeNull();
  });
});

describe("fonctions pures", () => {
  it("estDocumentSupprime : jamais pour le web, absent = disponible", () => {
    expect(estDocumentSupprime({ type: "cours", etat: "document_supprime" })).toBe(true);
    expect(estDocumentSupprime({ type: "visuel", etat: "document_supprime" })).toBe(true);
    expect(estDocumentSupprime({ type: "web", etat: "document_supprime" })).toBe(false);
    expect(estDocumentSupprime({ type: "cours" })).toBe(false);
    expect(estDocumentSupprime({ type: "cours", etat: "disponible" })).toBe(false);
  });

  it("indexNavigable saute les Sources supprimées dans les deux sens", () => {
    const l = [S1, S2, S3] as never[];
    expect(indexNavigable(l, 0, 1)).toBe(2);
    expect(indexNavigable(l, 2, -1)).toBe(0);
    expect(indexNavigable(l, 2, 1)).toBeNull();
    expect(indexNavigable(l, 0, -1)).toBeNull();
    expect(indexNavigable([S1, S2] as never[], 0, 1)).toBeNull();
  });
});
