import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MESSAGES_ERREURS, TEXTES_ACTIONS, TEXTES_ENVOI, TEXTES_ETAPES, TEXTES_GARDE_FOUS, TEXTES_PANNES, TEXTES_RETRAIT, annonceRetrait, retraitPourMotif } from "@/lib/messages";
import { reinitialiserEnvoi } from "@/lib/sessions/envoi";
import { lignesEtapes } from "@/lib/sessions/etapes";

// Story 5.8 : Réponse retirée, en direct et rechargée ; « Reformuler » (nouvel identifiant, rien de masqué) et « Renvoyer »
// (même identifiant) ; aucune source, action, citation ni note ; textes par motif sans jargon.

const listerMessages = vi.fn();
const envoyerQuestion = vi.fn();
const regenererReponse = vi.fn();
vi.mock("next/navigation", () => ({ usePathname: () => "/accueil" }));
vi.mock("@/lib/sessions/api", () => ({
  listerMessages: (...a: unknown[]) => listerMessages(...a),
  creerSession: vi.fn(),
  envoyerQuestion: (...a: unknown[]) => envoyerQuestion(...a),
  regenererReponse: (...a: unknown[]) => regenererReponse(...a),
  evaluerMessage: vi.fn(),
}));

import type { MessageSession } from "@/lib/sessions/api";
import { VueSession } from "./vue-session";

const S = "00000000-0000-4000-8000-00000000000a";
const idm = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const MSG = idm(90);
const QUESTION = "Qu'est-ce que TCP ?";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const tick = (ms = 10) => act(() => new Promise<void>((r) => setTimeout(r, ms)));
const champ = () => screen.getByRole("textbox", { name: "Votre question" }) as HTMLTextAreaElement;
const envoyerBtn = () => screen.getByRole("button", { name: "Envoyer la question" });
const bandeaux = () => screen.queryAllByTestId("banner-guardrail");

const MOTIFS = [
  ["sources_insuffisantes", "Réponse retirée : sources insuffisantes. Reformulez votre question.", "Reformuler"],
  ["verification_indisponible", "Réponse retirée : la vérification n'a pas pu être effectuée. Renvoyez votre question dans un instant.", "Renvoyer"],
  ["contenu_non_conforme", "Réponse retirée : elle ne respecte pas les règles de l'assistant.", "Reformuler"],
] as const;

function msg(n: number, role: "utilisateur" | "assistant", contenu: string, extra: Record<string, unknown> = {}): MessageSession {
  return { id: idm(n), role, contenu, statut: "ok", cree_le: "2026-11-14T10:00:00Z", ...extra } as MessageSession;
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
    jeton: (texte: string) => evenement("jeton", { texte }),
    retrait: (motif: string) => evenement("retrait", { message_id: MSG, motif }),
    fin: (extra: Record<string, unknown> = {}) =>
      evenement("fin", { message_id: MSG, statut: "ok", decision: "cours", issue: "ok", web_non_consulte: false, sujet_sensible: false, ...extra }),
  };
}

async function envoyerDansVue(f: ReturnType<typeof fluxControle>) {
  listerMessages.mockResolvedValue({ items: [] });
  envoyerQuestion.mockResolvedValueOnce(f.flux);
  render(<VueSession sessionId={S} />);
  fireEvent.change(champ(), { target: { value: QUESTION } });
  await waitFor(() => expect(envoyerBtn().getAttribute("aria-disabled")).toBeNull());
  fireEvent.click(envoyerBtn());
  await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(1));
}

/** Retrait complet d'une Réponse en direct : texte, étape de vérification, `retrait` puis `fin`. */
async function retirerEnDirect(motif: string) {
  const f = fluxControle();
  await envoyerDansVue(f);
  await f.evenement("etape", { etape: "verification" });
  await f.jeton("Texte secret déjà affiché");
  await f.retrait(motif);
  await f.fin({ statut: "retiree" });
  return f;
}

beforeEach(() => {
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  for (const m of [listerMessages, envoyerQuestion, regenererReponse]) m.mockReset();
  reinitialiserEnvoi();
  window.localStorage.clear();
});
afterEach(() => {
  cleanup();
  reinitialiserEnvoi();
  window.localStorage.clear();
});

describe("retrait en direct", () => {
  it("le texte déjà affiché est remplacé sur place par le bandeau, au même emplacement, sans point d'attente", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.jeton("Texte secret déjà affiché");
    const avant = screen.getByText("Texte secret déjà affiché").closest("article") as HTMLElement;
    const parent = avant.parentElement;
    const position = Array.from(parent!.children).indexOf(avant);
    expect(screen.getByRole("article", { name: "Réponse de Ragsco" })).toBeTruthy();
    await f.retrait("sources_insuffisantes");
    expect(screen.queryByText("Texte secret déjà affiché")).toBeNull();
    // Une seule Réponse affichée, au même rang dans la zone des messages : aucun saut de mise en page.
    const reponses = screen.getAllByRole("article", { name: "Réponse de Ragsco" });
    expect(reponses).toHaveLength(1);
    expect(reponses[0].parentElement).toBe(parent);
    expect(Array.from(parent!.children).indexOf(reponses[0])).toBe(position);
    expect(within(reponses[0]).getByTestId("banner-guardrail")).toBeTruthy();
    expect(screen.queryAllByTestId("point-attente")).toHaveLength(0);
    // La bulle de question reste.
    expect(screen.getByText(QUESTION, { selector: "article div" })).toBeTruthy();
  });

  it("bandeau shield-alert teinté warning, jamais rouge ; aucune source, citation, action, note de sujet sensible ni note web", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.jeton("Texte avec citation [1]");
    await f.evenement("sources", {
      message_id: MSG,
      cours: [{ numero: 1, type: "cours", document_id: idm(7), titre: "Cours réseaux", page: 3, section: null, extrait: "x" }],
      web: [],
    });
    await f.retrait("contenu_non_conforme");
    await f.fin({ statut: "retiree", sujet_sensible: true, web_non_consulte: true, decision: "web" });
    const b = screen.getByTestId("banner-guardrail");
    const icone = b.querySelector("svg");
    expect(icone?.getAttribute("class")).toContain("lucide-shield-alert");
    expect(icone?.getAttribute("class")).toMatch(/\btext-warning\b/);
    expect(b.className).toMatch(/\bbg-warning-soft\b/);
    expect(b.className).not.toMatch(/warning(?!-soft)/);
    expect(b.outerHTML).not.toMatch(/danger|destructive|red-|rouge/i);
    expect(screen.queryByText(/Cours réseaux/)).toBeNull();
    expect(screen.queryByText(/citation/)).toBeNull();
    for (const nom of [TEXTES_ACTIONS.copier, TEXTES_ACTIONS.regenerer, TEXTES_ACTIONS.utile, TEXTES_ACTIONS.peuUtile]) {
      expect(screen.queryByRole("button", { name: nom })).toBeNull();
    }
    expect(screen.queryByRole("group", { name: TEXTES_ACTIONS.groupe })).toBeNull();
    expect(screen.queryByText(TEXTES_ENVOI.sujetSensible)).toBeNull();
    expect(screen.queryByRole("complementary", { name: TEXTES_ENVOI.noteInformation })).toBeNull();
  });

  it("l'étape de vérification s'affiche comme les autres étapes (shield-check)", async () => {
    await retirerEnDirect("sources_insuffisantes");
    fireEvent.click(screen.getByRole("button", { name: TEXTES_ETAPES.voirLesEtapes }));
    const ligne = within(screen.getByTestId("etapes-recherche")).getByText(TEXTES_ETAPES.verification);
    expect(ligne.textContent).toBe("Vérification de la réponse");
    expect(ligne.closest("li")?.querySelector("svg")?.getAttribute("class")).toContain("lucide-shield-check");
  });

  it("l'événement `fin` rend le compositeur actif et le bouton Stop disparaît", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.jeton("Début");
    await f.retrait("sources_insuffisantes");
    expect(screen.queryByRole("button", { name: TEXTES_PANNES.arreter })).not.toBeNull(); // génération encore ouverte
    await f.fin({ statut: "retiree" });
    await waitFor(() => expect(screen.queryByRole("button", { name: "Envoyer la question" })).not.toBeNull());
  });

  it("annonce unique : « Réponse retirée. » puis le texte du bandeau, dans la région aria-live", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.jeton("Début");
    await f.retrait("verification_indisponible");
    const attendu = annonceRetrait("verification_indisponible");
    expect(attendu).toBe(`Réponse retirée. ${retraitPourMotif("verification_indisponible").texte}`);
    const region = screen.getByRole("region", { name: "Conversation" });
    expect(region.getAttribute("aria-live")).toBe("polite");
    expect(within(region).getAllByText(attendu)).toHaveLength(1);
    await f.fin({ statut: "retiree" });
    expect(within(region).getAllByText(attendu)).toHaveLength(1); // pas de seconde annonce à `fin`
    // Le bandeau lui-même n'est pas une région vivante : la Réponse est `aria-live="off"`.
    expect(screen.getByTestId("banner-guardrail").closest("article")?.getAttribute("aria-live")).toBe("off");
    expect(screen.getByTestId("banner-guardrail").getAttribute("role")).toBeNull();
  });
});

describe("textes et boutons par motif", () => {
  it.each(MOTIFS)("%s : texte exact et bouton « %s » unique, de 44 px, sans jargon", async (motif, texte, nomBouton) => {
    await retirerEnDirect(motif);
    const b = screen.getByTestId("banner-guardrail");
    expect(b.querySelector("p")?.textContent).toBe(texte);
    const boutons = within(b).getAllByRole("button");
    expect(boutons).toHaveLength(1);
    expect(boutons[0].textContent).toBe(nomBouton);
    expect(boutons[0].className).toContain("min-h-touch");
    expect(boutons[0].className).toMatch(/primary|bg-accent/);
    expect(b.textContent?.toLowerCase()).not.toMatch(/fondement|canari|garde-fou|injection|prompt|règle de|catégorie|contrôleur|modèle|verbatim|n-gramme/);
  });

  it("textes lus dans lib/messages, motif inconnu ou absent : phrase neutre avec « Reformuler »", () => {
    expect(retraitPourMotif("sources_insuffisantes").texte).toBe(TEXTES_RETRAIT.motifs.sources_insuffisantes);
    expect(retraitPourMotif("reponse_trop_longue").action).toBe("reformuler");
    expect(retraitPourMotif("inconnu")).toEqual({ texte: TEXTES_RETRAIT.motifs.contenu_non_conforme, action: "reformuler" });
    expect(retraitPourMotif(null).action).toBe("reformuler");
    expect(retraitPourMotif(undefined).texte).toBe(TEXTES_RETRAIT.motifs.contenu_non_conforme);
    const tous = Object.values(TEXTES_RETRAIT.motifs).join(" ");
    expect(tous).not.toMatch(/!|\p{Extended_Pictographic}/u);
    expect(Object.values(TEXTES_RETRAIT.motifs).every((t) => t.startsWith("Réponse retirée"))).toBe(true);
  });

  it("trois états distincts : refus, retrait, panne n'ont ni le même texte ni les mêmes boutons", () => {
    const refus = MESSAGES_ERREURS.REFUS_GARDE_FOU;
    const panne = MESSAGES_ERREURS.FOURNISSEUR_IA_INDISPONIBLE;
    const textes = new Set([refus, panne, ...Object.values(TEXTES_RETRAIT.motifs)]);
    expect(textes.size).toBe(2 + Object.values(TEXTES_RETRAIT.motifs).length);
  });

  it("table de présentation : l'étape `verification` a sa ligne", () => {
    const l = lignesEtapes([{ nom: "etape", etape: "verification", decision: null, nbDocuments: null, nbPassages: null } as never]);
    expect(l.map((x) => x.texte)).toEqual(["Vérification de la réponse"]);
  });
});

describe("« Reformuler » et « Renvoyer »", () => {
  it("« Reformuler » : question dans le compositeur (focus), rien de supprimé, NOUVEL identifiant à l'envoi suivant", async () => {
    await retirerEnDirect("sources_insuffisantes");
    await tick();
    expect(champ().value).toBe("");
    const premier = envoyerQuestion.mock.calls[0][1] as { client_message_id: string; contenu: string };
    expect(premier.client_message_id).toMatch(UUID);
    fireEvent.click(within(screen.getByTestId("banner-guardrail")).getByRole("button", { name: TEXTES_GARDE_FOUS.reformuler }));
    expect(champ().value).toBe(QUESTION);
    expect(document.activeElement).toBe(champ());
    // Rien n'est retiré ni masqué : bandeau et bulle de question restent.
    expect(bandeaux()).toHaveLength(1);
    expect(screen.getByText(QUESTION, { selector: "article div" })).toBeTruthy();
    // Envoi suivant : nouvelle question, nouvel identifiant ; l'ancienne Réponse retirée reste dans l'historique.
    envoyerQuestion.mockResolvedValueOnce(fluxControle().flux);
    await waitFor(() => expect(envoyerBtn().getAttribute("aria-disabled")).toBeNull());
    fireEvent.click(envoyerBtn());
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(2));
    const second = envoyerQuestion.mock.calls[1][1] as { client_message_id: string; contenu: string };
    expect(second.client_message_id).toMatch(UUID);
    expect(second.client_message_id).not.toBe(premier.client_message_id);
    expect(second.contenu).toBe(QUESTION);
    expect(screen.getAllByText(QUESTION, { selector: "article div" })).toHaveLength(2);
    expect(bandeaux()).toHaveLength(1);
    // Plus la dernière question : le bandeau retiré n'a plus de bouton.
    expect(within(screen.getByTestId("banner-guardrail")).queryAllByRole("button")).toHaveLength(0);
  });

  it("« Reformuler » avec une saisie déjà commencée : la question est placée avant la saisie", async () => {
    await retirerEnDirect("contenu_non_conforme");
    await tick();
    fireEvent.change(champ(), { target: { value: "Autre idée" } });
    fireEvent.click(within(screen.getByTestId("banner-guardrail")).getByRole("button", { name: "Reformuler" }));
    expect(champ().value).toBe(`${QUESTION}\nAutre idée`);
  });

  it("« Renvoyer » : même client_message_id et même contenu ; la Réponse retirée est remplacée par la nouvelle génération", async () => {
    await retirerEnDirect("verification_indisponible");
    const premier = envoyerQuestion.mock.calls[0][1] as { client_message_id: string; contenu: string };
    const f2 = fluxControle();
    envoyerQuestion.mockResolvedValueOnce(f2.flux);
    fireEvent.click(within(screen.getByTestId("banner-guardrail")).getByRole("button", { name: TEXTES_PANNES.renvoyer }));
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(2));
    const second = envoyerQuestion.mock.calls[1][1] as { client_message_id: string; contenu: string };
    expect(second.client_message_id).toBe(premier.client_message_id);
    expect(second.contenu).toBe(premier.contenu);
    await f2.jeton("Nouvelle réponse");
    expect(screen.getByText("Nouvelle réponse")).toBeTruthy();
    expect(bandeaux()).toHaveLength(0);
    // Une seule bulle de question : aucune nouvelle question.
    expect(screen.getAllByText(QUESTION, { selector: "article div" })).toHaveLength(1);
  });
});

describe("Réponse retirée rechargée depuis l'historique", () => {
  const motifRecharge = (motif: string | null) =>
    listerMessages.mockResolvedValue({
      items: [msg(1, "utilisateur", QUESTION), msg(2, "assistant", "", { statut: "retiree", motif_retrait: motif })],
      next_cursor: null,
    });

  it.each(MOTIFS)("%s : bandeau à la place de la Réponse, question visible, aucun texte, bouton « %s » sous la dernière question", async (motif, texte, nomBouton) => {
    motifRecharge(motif);
    render(<VueSession sessionId={S} />);
    const b = await screen.findByTestId("banner-guardrail");
    expect(b.querySelector("p")?.textContent).toBe(texte);
    expect(screen.getByText(QUESTION)).toBeTruthy();
    expect(within(b).getAllByRole("button").map((x) => x.textContent)).toEqual([nomBouton]);
    expect(screen.queryByRole("group", { name: TEXTES_ACTIONS.groupe })).toBeNull();
    expect(screen.queryByRole("button", { name: TEXTES_ACTIONS.utile })).toBeNull();
  });

  it("« Reformuler » rechargé : la question revient dans le compositeur, l'historique reste intact", async () => {
    motifRecharge("sources_insuffisantes");
    render(<VueSession sessionId={S} />);
    const b = await screen.findByTestId("banner-guardrail");
    fireEvent.click(within(b).getByRole("button", { name: "Reformuler" }));
    expect(champ().value).toBe(QUESTION);
    expect(document.activeElement).toBe(champ());
    expect(bandeaux()).toHaveLength(1);
    expect(screen.getByText(QUESTION, { selector: "article div" })).toBeTruthy();
  });

  it("une ancienne Réponse retirée affiche le bandeau sans bouton ; seule la dernière question en propose", async () => {
    listerMessages.mockResolvedValue({
      items: [
        msg(1, "utilisateur", "Première ?"),
        msg(2, "assistant", "", { statut: "retiree", motif_retrait: "sources_insuffisantes" }),
        msg(3, "utilisateur", "Seconde ?"),
        msg(4, "assistant", "", { statut: "retiree", motif_retrait: "contenu_non_conforme" }),
      ],
      next_cursor: null,
    });
    render(<VueSession sessionId={S} />);
    await screen.findAllByTestId("banner-guardrail");
    const [ancien, recent] = bandeaux();
    expect(within(ancien).queryAllByRole("button")).toHaveLength(0);
    expect(within(recent).getAllByRole("button")).toHaveLength(1);
  });

  it("motif absent (ancienne Réponse retirée) : phrase neutre ; un texte de repli n'est jamais celui du serveur", async () => {
    motifRecharge(null);
    render(<VueSession sessionId={S} />);
    const b = await screen.findByTestId("banner-guardrail");
    expect(b.querySelector("p")?.textContent).toBe(TEXTES_RETRAIT.motifs.contenu_non_conforme);
  });
});
