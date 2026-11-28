import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TEXTES_ACTIONS, TEXTES_REPONSE, TEXTES_SOURCES } from "@/lib/messages";

const listerMessages = vi.fn();
const envoyerQuestion = vi.fn();
vi.mock("@/lib/sessions/api", () => ({
  listerMessages: (...a: unknown[]) => listerMessages(...a),
  envoyerQuestion: (...a: unknown[]) => envoyerQuestion(...a),
  creerSession: vi.fn(),
  regenererReponse: vi.fn(),
  evaluerMessage: vi.fn(),
}));

import type { MessageSession } from "@/lib/sessions/api";
import { reinitialiserEnvoi } from "@/lib/sessions/envoi";
import { texteACopier } from "./actions-reponse";
import { VueSession } from "./vue-session";

const M = "[[HORS_COURS]]";
const S = "00000000-0000-4000-8000-00000000000a";
const idm = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const SOURCE = {
  id: idm(70),
  etat: "disponible",
  ordre: 1,
  type: "cours",
  titre: "reseaux.pdf",
  page_ou_section: "p. 3",
  extrait: "TCP est fiable.",
};
const tick = (ms = 10) => act(() => new Promise<void>((r) => setTimeout(r, ms)));

function msg(n: number, role: "utilisateur" | "assistant", contenu: string, extra: Record<string, unknown> = {}): MessageSession {
  return { id: idm(n), role, contenu, statut: "ok", cree_le: "2026-11-28T10:00:00Z", ...extra } as MessageSession;
}

function fluxControle() {
  let ctrl!: ReadableStreamDefaultController<Uint8Array>;
  const flux = new ReadableStream<Uint8Array>({
    start(c) {
      ctrl = c;
    },
  });
  const enc = new TextEncoder();
  const evenement = (nom: string, donnees: unknown) =>
    act(async () => {
      ctrl.enqueue(enc.encode(`event: ${nom}\ndata: ${JSON.stringify(donnees)}\n\n`));
      await tick(0);
    });
  return {
    flux,
    evenement,
    jeton: async (texte: string) => {
      await evenement("jeton", { texte });
      await tick(120); // rendu regroupé
    },
    fin: (extra: Record<string, unknown> = {}) =>
      evenement("fin", {
        message_id: idm(90),
        statut: "ok",
        decision: "cours",
        issue: "ok",
        web_non_consulte: false,
        sujet_sensible: false,
        ...extra,
      }),
  };
}

beforeEach(() => {
  listerMessages.mockReset();
  envoyerQuestion.mockReset();
  reinitialiserEnvoi();
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  window.localStorage.clear();
  Object.defineProperty(navigator, "clipboard", { value: undefined, configurable: true });
});
afterEach(() => {
  cleanup();
  reinitialiserEnvoi();
  window.getSelection()?.removeAllRanges();
});

async function ouvrir(...items: MessageSession[]) {
  listerMessages.mockResolvedValue({ items });
  render(<VueSession sessionId={S} />);
  await screen.findByRole("region", { name: "Conversation" });
}
const historique = (contenu: string, extra: Record<string, unknown> = {}) =>
  ouvrir(msg(1, "utilisateur", "Q"), msg(2, "assistant", contenu, extra));

async function direct(question = "Q2") {
  await ouvrir();
  const f = fluxControle();
  envoyerQuestion.mockResolvedValue(f.flux);
  fireEvent.change(screen.getByRole("textbox", { name: "Votre question" }), { target: { value: question } });
  fireEvent.click(screen.getByRole("button", { name: "Envoyer la question" }));
  await waitFor(() => expect(envoyerQuestion).toHaveBeenCalled());
  return f;
}

const bloc = () => screen.queryByRole("region", { name: TEXTES_REPONSE.horsCoursTitre });
const reponse = () => screen.getAllByRole("article")[1];
const texte = () => reponse().textContent ?? "";
const cours = () => reponse().querySelector("[data-texte-reponse]")!.textContent;
const boutonsCitation = (zone: Element) => within(zone as HTMLElement).queryAllByRole("button", { name: /^Source \d/ });

function verifierDeuxParties() {
  const zone = bloc()!;
  const cours = reponse().querySelector("[data-texte-reponse]")!;
  expect(cours.textContent).toContain("Partie A");
  expect(cours.textContent).not.toContain("Partie B");
  expect(boutonsCitation(cours)).toHaveLength(1);
  const chips = screen.getByTestId("sources-de-cours");
  // Ordre : texte du cours, chips, puis le bloc.
  expect(cours.compareDocumentPosition(chips) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(chips.compareDocumentPosition(zone) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(zone.textContent).toBe(
    TEXTES_REPONSE.horsCoursTitre + TEXTES_REPONSE.horsCoursMention + "Partie B." + TEXTES_REPONSE.horsCoursFin,
  );
  expect(within(zone).queryAllByRole("button")).toHaveLength(0);
  expect(zone.className).toContain("border-dashed");
  expect(zone.className).toContain("border-border-strong");
  expect(zone.querySelector("svg")!.getAttribute("aria-hidden")).toBe("true");
  expect(within(zone).getByRole("heading", { name: TEXTES_REPONSE.horsCoursTitre })).toBeTruthy();
  expect(within(zone).getByText(TEXTES_REPONSE.horsCoursFin).className).toContain("sr-only");
  expect(screen.queryByTestId("sans-partie-cours")).toBeNull();
  expect(texte()).not.toContain("[[");
}

const DEUX = `Partie A [1].\n\n${M}\nPartie B [1].`;

describe("deux parties", () => {
  it("historique", async () => {
    await historique(DEUX, { sources: [SOURCE], decision: "mixte", issue: "ok" });
    verifierDeuxParties();
    expect(screen.getByText(TEXTES_SOURCES.groupeCours)).toBeTruthy();
  });

  it("en direct : début de marqueur masqué, complément sans citation pendant la génération, puis même rendu", async () => {
    const f = await direct();
    await f.jeton("Partie A [1].\n\n[[HORS_");
    expect(cours()).toBe("Partie A.");
    expect(bloc()).toBeNull();
    await f.jeton("COURS]]\nPartie B [1");
    expect(texte()).not.toContain("[");
    expect(bloc()!.textContent).toContain("Partie B");
    // Curseur d'écriture : sur le bloc, plus sur la partie cours.
    expect(reponse().querySelectorAll("[data-curseur]")).toHaveLength(1);
    expect(bloc()!.hasAttribute("data-curseur")).toBe(true);
    expect(bloc()!.classList.contains("curseur-ecriture")).toBe(true);
    await f.jeton("].");
    expect(bloc()!.textContent).toContain("Partie B.");
    await f.evenement("sources", { message_id: idm(90), cours: [SOURCE], web: [] });
    await f.fin({ decision: "mixte" });
    await waitFor(() => expect(screen.getByTestId("sources-de-cours")).toBeTruthy());
    verifierDeuxParties();
    expect(reponse().querySelector("[data-curseur]")).toBeNull();
    expect(bloc()!.classList.contains("curseur-ecriture")).toBe(false);
  });
});

describe("bloc seul", () => {
  function verifier() {
    expect(bloc()!.textContent).toContain("Partie B");
    const phrase = screen.getByTestId("sans-partie-cours");
    expect(phrase.textContent).toBe("Vos cours ne traitent pas ce point.");
    expect(phrase.compareDocumentPosition(bloc()!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.queryByTestId("ouverture-web")).toBeNull();
  }

  it("historique, décision web : pas de phrase web", async () => {
    await historique(`${M}\nPartie B`, { decision: "web", issue: "ok" });
    verifier();
  });

  it("en direct : bloc seul pendant la génération, phrase à la fin", async () => {
    const f = await direct();
    await f.jeton(`${M}\nPartie B`);
    expect(bloc()).not.toBeNull();
    expect(screen.queryByTestId("sans-partie-cours")).toBeNull();
    await f.fin({ decision: "web" });
    await waitFor(() => expect(screen.getByTestId("sans-partie-cours")).toBeTruthy());
    verifier();
  });

  it.each(["interrompue", "erreur"])("réponse %s : bloc, sans la phrase", async (statut) => {
    await historique(`${M}\nPartie B [1]\n\n[[HORS_`, { statut });
    expect(bloc()!.textContent).toContain("Partie B");
    expect(texte()).not.toContain("[");
    expect(screen.queryByTestId("sans-partie-cours")).toBeNull();
  });

  it("en direct, erreur en cours de flux : début de marqueur toujours masqué", async () => {
    const f = await direct();
    await f.jeton("Partie A.\n\n[[HORS_");
    await f.evenement("erreur", { code: "ERREUR_INTERNE", message: "x" });
    await tick(120);
    expect(document.body.textContent).toContain("Partie A.");
    expect(document.body.textContent).not.toContain("[[");
  });
});

describe("sans bloc", () => {
  it.each([
    ["deux marqueurs", `Partie A.\n${M}\nPartie B.\n${M}\nC.`],
    ["marqueur dans une phrase", `Partie A ${M} Partie B.`],
  ])("mal formé (%s), historique et direct : aucun bloc ni marqueur", async (_nom, contenu) => {
    await historique(contenu);
    expect(bloc()).toBeNull();
    expect(texte()).toContain("Partie B");
    expect(texte()).not.toContain("HORS_COURS");
    cleanup();
    const f = await direct();
    await f.jeton(contenu);
    await f.fin();
    await tick();
    expect(bloc()).toBeNull();
    expect(texte()).not.toContain("HORS_COURS");
  });

  // Contenu non normalisé : avec `TUTEUR_COMPLEMENT` allumé, le texte enregistré par le serveur n'a plus ce marqueur.
  it("marqueur dans un bloc de code : affiché comme code, aucun bloc, pour le même texte en direct et en historique", async () => {
    const contenu = `Exemple :\n\n\`\`\`\n${M}\n\`\`\``;
    await historique(contenu);
    expect(bloc()).toBeNull();
    expect(reponse().querySelector("pre")!.textContent).toBe(M);
    cleanup();
    const f = await direct();
    await f.jeton(contenu);
    await f.fin();
    await tick();
    expect(bloc()).toBeNull();
    expect(reponse().querySelector("pre")!.textContent).toBe(M);
  });

  it("web réel sans marqueur : phrase web comme avant", async () => {
    await historique("Réponse du web.", { decision: "web", issue: "ok" });
    expect(screen.getByTestId("ouverture-web").textContent).toBe(TEXTES_REPONSE.ouvertureWeb);
    cleanup();
    const f = await direct();
    await f.jeton("Réponse du web.");
    await f.fin({ decision: "web" });
    await waitFor(() => expect(screen.getByTestId("ouverture-web")).toBeTruthy());
    expect(bloc()).toBeNull();
  });

  it("web ok avec un marqueur sans bloc : pas de phrase web, en direct comme en historique", async () => {
    const contenu = `A ${M} B`;
    await historique(contenu, { decision: "web", issue: "ok" });
    expect(cours()).toBe("A  B");
    expect(bloc()).toBeNull();
    expect(screen.queryByTestId("ouverture-web")).toBeNull();
    cleanup();
    const f = await direct();
    await f.jeton(contenu);
    await f.fin({ decision: "web" });
    await tick(120);
    expect(cours()).toBe("A  B");
    expect(bloc()).toBeNull();
    expect(screen.queryByTestId("ouverture-web")).toBeNull();
  });

  it("la question de l'étudiant est affichée telle quelle, en historique et en direct", async () => {
    const question = `Que fait ${M} [1] ?`;
    await ouvrir(msg(1, "utilisateur", question), msg(2, "assistant", "R."));
    expect(screen.getAllByRole("article")[0].textContent).toBe(question);
    cleanup();
    await direct(question);
    expect(screen.getAllByRole("article")[0].textContent).toBe(question);
    expect(bloc()).toBeNull();
  });

  it("réponse retirée : ni bloc ni texte", async () => {
    await historique("", { statut: "retiree", motif_retrait: "sources_insuffisantes" });
    expect(bloc()).toBeNull();
    cleanup();
    const f = await direct();
    await f.jeton(DEUX);
    await f.evenement("retrait", { motif: "sources_insuffisantes" });
    await f.fin({ statut: "retiree" });
    await tick(120);
    expect(bloc()).toBeNull();
    expect(document.body.textContent).not.toContain("Partie B");
  });
});

describe("copie", () => {
  const COPIE = `Partie A.\n\n${TEXTES_REPONSE.horsCoursTitre}\n${TEXTES_REPONSE.horsCoursMention}\n\nPartie B.`;

  it("deux parties : titre et mention présents, jamais le marqueur ; bloc seul : sans la phrase", () => {
    expect(texteACopier(DEUX)).toBe(COPIE);
    expect(texteACopier(`${M}\nPartie B.`)).toBe(COPIE.slice("Partie A.\n\n".length));
    expect(texteACopier(`Partie A.\n${M}\n[1]`)).toBe("Partie A.");
    expect(texteACopier(`Partie A ${M} fin.`)).toBe("Partie A  fin.");
  });

  it("le bouton « Copier » écrit ce texte", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await historique(DEUX, { sources: [SOURCE] });
    fireEvent.click(screen.getByRole("button", { name: TEXTES_ACTIONS.copier }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(COPIE));
  });

  it("copie refusée : la sélection de repli couvre la partie cours et le bloc avec son titre", async () => {
    await historique(DEUX, { sources: [SOURCE] });
    fireEvent.click(screen.getByRole("button", { name: TEXTES_ACTIONS.copier }));
    await tick();
    const selection = window.getSelection()!.toString();
    for (const attendu of ["Partie A", TEXTES_REPONSE.horsCoursTitre, TEXTES_REPONSE.horsCoursMention, "Partie B."]) {
      expect(selection).toContain(attendu);
    }
    expect(selection).not.toContain(M);
  });
});
