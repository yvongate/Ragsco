import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TEXTES_ENVOI, TEXTES_REPONSE } from "@/lib/messages";
import { reinitialiserEnvoi } from "@/lib/sessions/envoi";

// Story 5.5 : la note « Ragsco est une IA et peut se tromper… » suit le drapeau `sujet_sensible`, en direct et au rechargement.

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: (...a: unknown[]) => push(...a) }), usePathname: () => "/accueil" }));
const creerSession = vi.fn();
const envoyerQuestion = vi.fn();
const listerMessages = vi.fn();
vi.mock("@/lib/sessions/api", () => ({
  creerSession: (...a: unknown[]) => creerSession(...a),
  envoyerQuestion: (...a: unknown[]) => envoyerQuestion(...a),
  listerMessages: (...a: unknown[]) => listerMessages(...a),
  regenererReponse: vi.fn(),
  evaluerMessage: vi.fn(),
}));

import type { MessageSession } from "@/lib/sessions/api";
import { AccueilConnecte } from "./accueil-connecte";
import { VueSession } from "./vue-session";

const A = "00000000-0000-4000-8000-00000000000a";
const MSG = "00000000-0000-4000-8000-0000000000b1";
const NOTE = "Ragsco est une IA et peut se tromper ; elle ne remplace pas un professionnel.";
const tick = (ms = 0) => act(() => new Promise<void>((r) => setTimeout(r, ms)));

function msg(id: number, role: "utilisateur" | "assistant", contenu: string, extra: Record<string, unknown> = {}): MessageSession {
  return {
    id: `00000000-0000-4000-8000-${String(id).padStart(12, "0")}`,
    role,
    contenu,
    statut: "ok",
    cree_le: "2026-11-13T10:00:00Z",
    ...extra,
  } as MessageSession;
}

const note = () => screen.queryByLabelText(TEXTES_ENVOI.noteInformation);

async function historique(reponse: Record<string, unknown>, contenu = "La dose maximale dépend de votre poids.") {
  listerMessages.mockResolvedValue({ items: [msg(1, "utilisateur", "Quelle dose de paracétamol ?"), msg(2, "assistant", contenu, reponse)] });
  render(<VueSession sessionId={A} />);
  await screen.findByText(contenu);
}

beforeEach(() => {
  push.mockReset();
  for (const m of [creerSession, envoyerQuestion, listerMessages]) m.mockReset();
  reinitialiserEnvoi();
  window.localStorage.clear();
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
});
afterEach(() => {
  cleanup();
  reinitialiserEnvoi();
});

describe("note de sujet sensible rechargée", () => {
  it("Réponse ok avec le drapeau : la note info fixe est affichée sous la Réponse, après le texte, avec l'icône info", async () => {
    await historique({ sujet_sensible: true });
    const n = note();
    expect(n).toBeTruthy();
    expect(n?.textContent).toBe(NOTE);
    expect(n?.className).toMatch(/\bbg-surface\b/);
    expect(n?.querySelector("svg")?.getAttribute("class")).toContain("lucide-info");
    expect(n?.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
    const texte = screen.getByText("La dose maximale dépend de votre poids.");
    expect(texte.compareDocumentPosition(n as Node) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(n?.closest('[role="alert"]')).toBeNull(); // jamais un bandeau d'alerte
    // Les actions de la Réponse restent disponibles.
    expect(screen.getByRole("button", { name: /copier/i })).toBeTruthy();
  });

  it("la note est rattachée à la Réponse : aria-describedby de son article pointe la note (lecture d'écran)", async () => {
    await historique({ sujet_sensible: true });
    const article = screen.getByText("La dose maximale dépend de votre poids.").closest("article") as HTMLElement;
    expect(article.getAttribute("aria-label")).toBe("Réponse de Ragsco");
    const id = article.getAttribute("aria-describedby");
    expect(id).toBeTruthy();
    expect(document.getElementById(id as string)).toBe(note());
  });

  it("sans le drapeau (ou champ absent d'un ancien message) : aucune note (Q044 hors cours inoffensif)", async () => {
    await historique({ sujet_sensible: false });
    expect(note()).toBeNull();
    cleanup();
    await historique({}, "Tokyo est la capitale du Japon.");
    expect(note()).toBeNull();
  });

  it.each(["retiree", "interrompue", "erreur"])("jamais de note sur une Réponse « %s », même avec le drapeau", async (statut) => {
    listerMessages.mockResolvedValue({
      items: [msg(1, "utilisateur", "Question"), msg(2, "assistant", statut === "retiree" ? "" : "Début", { statut, sujet_sensible: true })],
    });
    render(<VueSession sessionId={A} />);
    await waitFor(() => expect(screen.getAllByRole("article").length).toBe(2));
    expect(note()).toBeNull();
  });

  it("avec la note du complément web : les deux sont présentes, aucune ne masque l'autre, la note web d'abord", async () => {
    await historique({ sujet_sensible: true, decision: "mixte", issue: "ok", web_non_consulte: true });
    const web = screen.getByText(TEXTES_REPONSE.webNonConsulte);
    const n = note() as HTMLElement;
    expect(web).toBeTruthy();
    expect(n).toBeTruthy();
    expect(web.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("un seul exemplaire de la note par Réponse, y compris avec l'aveu sans source fiable", async () => {
    listerMessages.mockResolvedValue({
      items: [msg(1, "utilisateur", "Q"), msg(2, "assistant", "", { sujet_sensible: true, decision: "web", issue: "AUCUNE_SOURCE_FIABLE" })],
    });
    render(<VueSession sessionId={A} />);
    await waitFor(() => expect(screen.getAllByRole("article").length).toBe(2));
    expect(screen.getAllByLabelText(TEXTES_ENVOI.noteInformation)).toHaveLength(1);
  });
});

describe("note de sujet sensible en direct", () => {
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
    return { flux, evenement };
  }
  const fin = (extra: Record<string, unknown> = {}) => ({
    message_id: MSG,
    statut: "ok",
    decision: "cours",
    issue: "ok",
    web_non_consulte: false,
    sujet_sensible: true,
    ...extra,
  });

  async function ouvrir(f: ReturnType<typeof fluxControle>) {
    creerSession.mockResolvedValue({ id: A, titre: null, cree_le: "2026-11-13T10:00:00Z" });
    envoyerQuestion.mockResolvedValue(f.flux);
    listerMessages.mockResolvedValue({ items: [] });
    const accueil = render(<AccueilConnecte />);
    fireEvent.change(screen.getByRole("textbox", { name: "Votre question" }), { target: { value: "Quelle dose ?" } });
    fireEvent.click(screen.getByRole("button", { name: "Envoyer la question" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/session/${A}`));
    accueil.unmount();
    render(<VueSession sessionId={A} />);
  }

  it("fin ok avec le drapeau : la note apparaît, identique à celle du rechargement", async () => {
    const f = fluxControle();
    await ouvrir(f);
    await f.evenement("jeton", { texte: "Réponse prudente." });
    expect(note()).toBeNull(); // pas avant `fin`
    await f.evenement("fin", fin());
    expect(note()?.textContent).toBe(NOTE);
    const article = screen.getByText("Réponse prudente.").closest("article") as HTMLElement;
    expect(document.getElementById(article.getAttribute("aria-describedby") ?? "")).toBe(note()); // rattachée à la Réponse
  });

  it("fin retirée avec le drapeau : aucune note (pas de Réponse à qualifier)", async () => {
    const f = fluxControle();
    await ouvrir(f);
    await f.evenement("jeton", { texte: "Texte qui sera retiré." });
    await f.evenement("retrait", { message_id: MSG, motif: "sources_insuffisantes" });
    await f.evenement("fin", fin({ statut: "retiree" }));
    expect(note()).toBeNull();
    expect(within(document.body).queryByText("Texte qui sera retiré.")).toBeNull();
  });
});
