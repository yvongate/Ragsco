import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MESSAGES_ERREURS, TEXTES_ETAPES } from "@/lib/messages";
import { definirDelaiAdoption, reinitialiserEnvoi, type EtapeRecue } from "@/lib/sessions/envoi";
import { lignesEtapes } from "@/lib/sessions/etapes";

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
import { AccueilConnecte } from "./accueil-connecte";
import { VueSession } from "./vue-session";

const A = "00000000-0000-4000-8000-00000000000a";
const MSG = "00000000-0000-4000-8000-0000000000f1";
const QUESTION = "Qu'est-ce que TCP ?";
const AVEU = "Je n'ai trouvé aucune source fiable pour répondre. Essayez de reformuler.";
const ANCIEN_TEXTE = "Aucune réponse n'a pu être produite à partir de vos cours.";
const tick = (ms = 10) => act(() => new Promise<void>((r) => setTimeout(r, ms)));

function mouvementReduit(actif: boolean) {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: (requete: string) => ({
      matches: actif && requete.includes("prefers-reduced-motion"),
      media: requete,
      addEventListener: () => {},
      removeEventListener: () => {},
    }),
  });
}

function fluxControle() {
  let ctrl!: ReadableStreamDefaultController<Uint8Array>;
  const flux = new ReadableStream<Uint8Array>({
    start(c) {
      ctrl = c;
    },
  });
  const enc = new TextEncoder();
  const envoyer = (nom: string, donnees: unknown) =>
    act(async () => {
      ctrl.enqueue(enc.encode(`event: ${nom}\ndata: ${JSON.stringify(donnees)}\n\n`));
      await tick(0);
    });
  return { flux, evenement: envoyer, jeton: (texte: string) => envoyer("jeton", { texte }) };
}

const fin = (extra: Record<string, unknown> = {}) => ({
  message_id: MSG,
  statut: "ok",
  decision: "cours",
  issue: "ok",
  web_non_consulte: false,
  sujet_sensible: false,
  ...extra,
});

async function ouvrirSessionDepuisAccueil(f: ReturnType<typeof fluxControle>) {
  creerSession.mockResolvedValue({ id: A, titre: null, cree_le: "2026-11-13T10:00:00Z" });
  envoyerQuestion.mockResolvedValue(f.flux);
  const accueil = render(<AccueilConnecte />);
  fireEvent.change(screen.getByRole("textbox", { name: "Votre question" }), { target: { value: QUESTION } });
  fireEvent.click(screen.getByRole("button", { name: "Envoyer la question" }));
  await waitFor(() => expect(push).toHaveBeenCalledWith(`/session/${A}`));
  accueil.unmount();
  render(<VueSession sessionId={A} />);
}

const etapes = () => screen.queryByTestId("etapes-recherche");
const lignes = () => within(etapes()!).queryAllByRole("listitem");
const texteLignes = () => lignes().map((l) => l.textContent);
const basculeur = () => screen.getByRole("button", { name: TEXTES_ETAPES.voirLesEtapes });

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

beforeEach(() => {
  push.mockReset();
  creerSession.mockReset();
  envoyerQuestion.mockReset();
  listerMessages.mockReset();
  reinitialiserEnvoi();
  window.localStorage.clear();
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  mouvementReduit(false);
});
afterEach(() => {
  cleanup();
  reinitialiserEnvoi();
  definirDelaiAdoption(5000);
  Reflect.deleteProperty(window, "matchMedia");
});

describe("étapes de la recherche", () => {
  it("avant le premier jeton : une ligne par étape, dans l'ordre, icônes décoratives, la dernière pulse", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    expect(etapes()).toBeNull(); // aucune étape reçue : seulement les points d'attente
    expect(screen.getAllByTestId("point-attente")).toHaveLength(3);

    await f.evenement("etape", { etape: "analyse" });
    await f.evenement("etape", { etape: "recherche", nb_documents: 3 });
    await f.evenement("etape", { etape: "notation", nb_passages: 4, nb_documents: 2 });
    await f.evenement("etape", { etape: "generation", decision: "cours" }); // aucune ligne

    expect(texteLignes()).toEqual([
      "Analyse de votre question",
      "Recherche dans 3 documents",
      "4 passages pertinents dans 2 documents",
    ]);
    lignes().forEach((l) => {
      expect(l.className).toContain("meta");
      expect(l.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
    });
    expect(lignes().map((l) => l.hasAttribute("data-actif"))).toEqual([false, false, true]);
    expect(lignes()[2].className).toContain("pulse-lent");
    expect(lignes()[1].className).not.toContain("pulse-lent");
    // Les points d'attente cèdent la place aux étapes ; rien n'est annoncé ligne par ligne.
    expect(screen.queryAllByTestId("point-attente")).toHaveLength(0);
    expect(etapes()!.getAttribute("aria-live")).toBe("off");
    expect(screen.queryByRole("button", { name: TEXTES_ETAPES.voirLesEtapes })).toBeNull();
  });

  it("singulier : « 1 passage pertinent dans 1 document », « Recherche dans 1 document »", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.evenement("etape", { etape: "recherche", nb_documents: 1 });
    await f.evenement("etape", { etape: "notation", nb_passages: 1, nb_documents: 1 });
    expect(texteLignes()).toEqual(["Recherche dans 1 document", "1 passage pertinent dans 1 document"]);
  });

  it("sous prefers-reduced-motion : aucune pulsation (la ligne reste marquée active)", async () => {
    mouvementReduit(true);
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.evenement("etape", { etape: "analyse" });
    expect(lignes()[0].hasAttribute("data-actif")).toBe(true);
    expect(lignes()[0].className).not.toContain("pulse-lent");
  });

  it("la pulsation est neutralisée en CSS sous mouvement réduit", async () => {
    const { readFileSync } = await import("node:fs");
    const { resolve } = await import("node:path");
    const css = readFileSync(resolve(process.cwd(), "src/app/globals.css"), "utf8");
    expect(css).toMatch(/@utility pulse-lent[\s\S]*prefers-reduced-motion: reduce[\s\S]*animation: none/);
  });

  it("dès le premier jeton : repli en une ligne dépliable (aria-expanded, clavier), dépli et repli", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.evenement("etape", { etape: "analyse" });
    await f.evenement("etape", { etape: "recherche", nb_documents: 2 });
    await f.jeton("Le protocole TCP");

    expect(lignes()).toHaveLength(0);
    const b = basculeur();
    expect(b.tagName).toBe("BUTTON"); // natif : Entrée et Espace l'activent
    expect(b.getAttribute("type")).toBe("button");
    expect(b.getAttribute("aria-expanded")).toBe("false");
    b.focus();
    expect(document.activeElement).toBe(b);

    fireEvent.click(b);
    expect(basculeur().getAttribute("aria-expanded")).toBe("true");
    expect(texteLignes()).toEqual(["Analyse de votre question", "Recherche dans 2 documents"]);
    expect(lignes().some((l) => l.hasAttribute("data-actif"))).toBe(false); // plus de pulsation

    fireEvent.click(basculeur());
    expect(basculeur().getAttribute("aria-expanded")).toBe("false");
    expect(lignes()).toHaveLength(0);

    // Après `fin`, les étapes restent repliées en une ligne.
    await f.evenement("fin", fin());
    expect(basculeur().getAttribute("aria-expanded")).toBe("false");
  });

  it("décision web : notation à 0 passage sans jargon, aucune ligne de génération trompeuse, puis l'aveu", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.evenement("etape", { etape: "analyse" });
    await f.evenement("etape", { etape: "recherche", nb_documents: 2 });
    await f.evenement("etape", { etape: "notation", nb_passages: 0, nb_documents: 0 });
    await f.evenement("etape", { etape: "generation", decision: "web" });
    expect(texteLignes()).toEqual([
      "Analyse de votre question",
      "Recherche dans 2 documents",
      "Aucun passage pertinent dans vos cours",
    ]);
    expect(etapes()!.textContent).not.toMatch(/g[ée]n[ée]ration|notation/i);

    await f.evenement("fin", fin({ decision: "web", issue: "AUCUNE_SOURCE_FIABLE" }));
    expect(screen.getAllByText(AVEU).length).toBeGreaterThan(0);
    expect(basculeur().getAttribute("aria-expanded")).toBe("false");
  });

  it("aucun jargon dans les textes visibles", () => {
    const textes = [
      TEXTES_ETAPES.voirLesEtapes,
      TEXTES_ETAPES.liste,
      TEXTES_ETAPES.analyse,
      TEXTES_ETAPES.recherche(null),
      TEXTES_ETAPES.recherche(0),
      TEXTES_ETAPES.recherche(1),
      TEXTES_ETAPES.recherche(5),
      TEXTES_ETAPES.passages(0, 0),
      TEXTES_ETAPES.passages(1, 1),
      TEXTES_ETAPES.passages(3, null),
      TEXTES_ETAPES.passages(3, 2),
    ];
    textes.forEach((t) => expect(t).not.toMatch(/embedding|tavily|notation|rrf|!/i));
  });

  it("table de présentation : étapes inconnues, generation et charges incomplètes ignorées proprement", () => {
    const e = (etape: string, nbDocuments: number | null = null, nbPassages: number | null = null) =>
      ({ nom: "etape", etape, decision: null, nbDocuments, nbPassages }) as EtapeRecue;
    expect(lignesEtapes([e("generation"), e("web"), e("constructor"), e("notation")])).toEqual([]);
    expect(lignesEtapes([e("recherche"), e("analyse")]).map((l) => l.texte)).toEqual([
      "Recherche dans vos documents",
      "Analyse de votre question",
    ]);
  });

  it("un message rechargé depuis l'historique n'a aucune étape", async () => {
    listerMessages.mockResolvedValue({
      items: [msg(1, "utilisateur", "Q ?"), msg(2, "assistant", "Réponse.", { decision: "cours", issue: "ok" })],
    });
    render(<VueSession sessionId={A} />);
    await screen.findByText("Réponse.");
    expect(etapes()).toBeNull();
    expect(screen.queryByRole("button", { name: TEXTES_ETAPES.voirLesEtapes })).toBeNull();
  });
});

describe("aveu « aucune source fiable »", () => {
  it("en direct : texte de lib/messages, sans puce ni citation, annonce unique, Session utilisable", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.evenement("etape", { etape: "recherche", nb_documents: 0 });
    await f.evenement("fin", fin({ decision: "web", issue: "AUCUNE_SOURCE_FIABLE" }));

    expect(AVEU).toBe(MESSAGES_ERREURS.AUCUNE_SOURCE_FIABLE);
    const reponse = screen.getAllByRole("article")[1];
    expect(reponse.textContent).toBe(AVEU);
    expect(within(reponse).queryAllByRole("link")).toHaveLength(0);
    // Story 3.12 : seule l'action « Régénérer la réponse » est proposée (ni puce de source, ni copie, ni pouces).
    expect(within(reponse).queryAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual(["Régénérer la réponse"]);
    expect(screen.queryByText(ANCIEN_TEXTE)).toBeNull();
    // Annoncé une seule fois : un seul paragraphe `sr-only` porte le texte (le message est en aria-live off).
    const annonces = Array.from(document.querySelectorAll("p.sr-only")).filter((p) => p.textContent === AVEU);
    expect(annonces).toHaveLength(1);
    expect(reponse.getAttribute("aria-live")).toBe("off");
    // La question reste affichée et la Session utilisable.
    expect(screen.getAllByRole("article")[0].textContent).toBe(QUESTION);
    const champ = screen.getByRole("textbox", { name: "Votre question" });
    fireEvent.change(champ, { target: { value: "Reformulée" } });
    expect(screen.getByRole("button", { name: "Envoyer la question" }).getAttribute("aria-disabled")).toBeNull();
  });

  it("rechargé : decision et issue de l'historique, même texte, sans puce, aucune annonce", async () => {
    listerMessages.mockResolvedValue({
      items: [
        msg(1, "utilisateur", "Q ?"),
        msg(2, "assistant", "", { decision: "web", issue: "AUCUNE_SOURCE_FIABLE" }),
        msg(3, "utilisateur", "Q2 ?"),
        msg(4, "assistant", "Une vraie réponse.", { decision: "cours", issue: "ok" }),
      ],
    });
    render(<VueSession sessionId={A} />);
    await screen.findByText("Une vraie réponse.");
    const articles = screen.getAllByRole("article");
    expect(articles).toHaveLength(4);
    expect(articles[1].textContent).toBe(AVEU);
    expect(within(articles[1]).queryAllByRole("link")).toHaveLength(0);
    expect(screen.getAllByText(AVEU)).toHaveLength(1); // jamais annoncé de nouveau au rechargement
    expect(screen.queryByText(ANCIEN_TEXTE)).toBeNull();
    expect(articles[3].textContent).toBe("Une vraie réponse.");
  });

  it("rechargé : sans issue (messages antérieurs), une réponse vide reste omise, jamais l'ancien texte", async () => {
    listerMessages.mockResolvedValue({ items: [msg(1, "utilisateur", "Q ?"), msg(2, "assistant", "")] });
    render(<VueSession sessionId={A} />);
    await screen.findByText("Q ?");
    expect(screen.getAllByRole("article")).toHaveLength(1);
    expect(screen.queryByText(AVEU)).toBeNull();
    expect(screen.queryByText(ANCIEN_TEXTE)).toBeNull();
  });
});
