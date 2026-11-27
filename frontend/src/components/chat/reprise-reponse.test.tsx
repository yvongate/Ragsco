import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TEXTES_ETAPES, TEXTES_PANNES } from "@/lib/messages";
import { lireEtatEnvoi, regenererDansSession, reinitialiserEnvoi, type EnvoiLocal } from "@/lib/sessions/envoi";
import { supplante } from "@/lib/sessions/conversation";
import { lignesEtapes } from "@/lib/sessions/etapes";
import { interpreterEvenement } from "@/lib/sse/evenements";

// Reprise après un premier refus du contrôle du fondement : à l'étape `reprise`, le texte refusé est effacé, « Je vérifie et
// je reformule » s'affiche, puis la nouvelle Réponse s'écrit en flux.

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

import { DELAI_REBOND_MS } from "./composer";
import { VueSession } from "./vue-session";

const S = "00000000-0000-4000-8000-00000000000a";
const MSG = "00000000-0000-4000-8000-000000000090";
const ANCIEN = "00000000-0000-4000-8000-000000000002";
const tick = (ms = 10) => act(() => new Promise<void>((r) => setTimeout(r, ms)));
const champ = () => screen.getByRole("textbox", { name: "Votre question" }) as HTMLTextAreaElement;

function fluxControle() {
  let ctrl!: ReadableStreamDefaultController<Uint8Array>;
  const flux = new ReadableStream<Uint8Array>({
    start(c) {
      ctrl = c;
    },
  });
  const enc = new TextEncoder();
  const trame = (nom: string, donnees: unknown) => `event: ${nom}\ndata: ${JSON.stringify(donnees)}\n\n`;
  const pousser = (texte: string) =>
    act(async () => {
      ctrl.enqueue(enc.encode(texte));
      await tick(0);
    });
  const fermer = () =>
    act(async () => {
      ctrl.close();
      await tick(0);
    });
  return { flux, pousser, trame, fermer, evenement: (nom: string, donnees: unknown) => pousser(trame(nom, donnees)) };
}

const fin = (statut = "ok") => ({ message_id: MSG, statut, decision: "cours", issue: "ok", web_non_consulte: false, sujet_sensible: false });

async function jusquAuPremierTexte(f: ReturnType<typeof fluxControle>) {
  listerMessages.mockResolvedValue({ items: [] });
  envoyerQuestion.mockResolvedValueOnce(f.flux);
  render(<VueSession sessionId={S} />);
  fireEvent.change(champ(), { target: { value: "Qu'est-ce que TCP ?" } });
  const bouton = screen.getByRole("button", { name: "Envoyer la question" });
  await waitFor(() => expect(bouton.getAttribute("aria-disabled")).toBeNull());
  fireEvent.click(bouton);
  await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(1));
  await f.evenement("jeton", { texte: "Texte refusé" });
  await screen.findByText("Texte refusé");
  await f.evenement("etape", { etape: "verification" });
}

/** Reprise commencée (un jeton reçu) puis abandonnée par Stop ou par une coupure du flux. */
async function abandonner(f: ReturnType<typeof fluxControle>, cause: "Stop" | "coupure") {
  await f.evenement("etape", { etape: "reprise", decision: "cours" });
  await f.evenement("jeton", { texte: "Reprise partielle" });
  await screen.findByText("Reprise partielle");
  if (cause === "Stop") {
    await tick(DELAI_REBOND_MS + 50); // anti-rebond du bouton envoyer / arrêter
    fireEvent.click(screen.getByRole("button", { name: TEXTES_PANNES.arreter }));
  }
  else await f.fermer();
  await tick();
}

function attendreRetrait(envoi: EnvoiLocal) {
  expect(envoi).toMatchObject({ phase: "termine", retiree: true, motifRetrait: "sources_insuffisantes", texte: "", sources: null, codePanne: null });
  expect(envoi.interrompue).not.toBe(true);
  expect(screen.getByTestId("banner-guardrail")).toBeTruthy();
  expect(screen.queryByText(/Texte refusé|Reprise partielle/)).toBeNull();
  expect(screen.queryByText(TEXTES_PANNES.generationInterrompue)).toBeNull();
}

beforeEach(() => {
  regenererReponse.mockReset();
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  listerMessages.mockReset();
  envoyerQuestion.mockReset();
  reinitialiserEnvoi();
  window.localStorage.clear();
});
afterEach(() => {
  cleanup();
  reinitialiserEnvoi();
});

describe("reprise après un premier refus", () => {
  it("l'étape `reprise` est lue et présentée « Je vérifie et je reformule »", () => {
    const e = interpreterEvenement("etape", { etape: "reprise", decision: "cours" });
    expect(e).toMatchObject({ nom: "etape", etape: "reprise", decision: "cours" });
    expect(lignesEtapes([e as never]).map((l) => l.texte)).toEqual(["Je vérifie et je reformule"]);
  });

  it("efface le texte affiché, montre l'étape active, puis la nouvelle Réponse seule", async () => {
    const f = fluxControle();
    await jusquAuPremierTexte(f);
    await f.evenement("etape", { etape: "reprise", decision: "cours" });
    expect(screen.queryByText("Texte refusé")).toBeNull();
    expect(lireEtatEnvoi().envois[0]).toMatchObject({ texte: "", sources: null, retiree: false, phase: "en_cours" });
    const lignes = within(screen.getByTestId("etapes-recherche")).getAllByRole("listitem");
    expect(lignes.at(-1)?.textContent).toBe(TEXTES_ETAPES.reprise);
    expect(lignes.at(-1)?.hasAttribute("data-actif")).toBe(true);
    await f.evenement("jeton", { texte: "Nouvelle réponse" });
    await screen.findByText("Nouvelle réponse");
    await f.evenement("etape", { etape: "verification" });
    await f.evenement("fin", fin());
    expect(lireEtatEnvoi().envois[0].texte).toBe("Nouvelle réponse");
    expect(screen.queryByText(/Texte refusé/)).toBeNull();
  });

  it("signal et premier jeton dans le même paquet : le texte refusé ne reste jamais à l'écran", async () => {
    const f = fluxControle();
    await jusquAuPremierTexte(f);
    await f.pousser(f.trame("etape", { etape: "reprise", decision: "cours" }) + f.trame("jeton", { texte: "Nouvelle réponse" }));
    expect(screen.queryByText("Texte refusé")).toBeNull();
    await screen.findByText("Nouvelle réponse");
  });

  it("reprise refusée : bandeau de retrait, aucun des deux textes", async () => {
    const f = fluxControle();
    await jusquAuPremierTexte(f);
    await f.evenement("etape", { etape: "reprise", decision: "cours" });
    await f.evenement("jeton", { texte: "Seconde tentative" });
    await f.evenement("retrait", { message_id: MSG, motif: "sources_insuffisantes" });
    await f.evenement("fin", fin("retiree"));
    expect(screen.getByTestId("banner-guardrail")).toBeTruthy();
    expect(screen.queryByText(/Texte refusé|Seconde tentative/)).toBeNull();
  });

  it.each(["Stop", "coupure"] as const)("%s après un jeton de la reprise : texte effacé, retrait affiché", async (cause) => {
    const f = fluxControle();
    await jusquAuPremierTexte(f);
    await abandonner(f, cause);
    attendreRetrait(lireEtatEnvoi().envois[0]);
    expect(screen.queryByText(TEXTES_PANNES.reponseInterrompue)).toBeNull();
  });

  it.each(["Stop", "coupure"] as const)("régénération, %s après un jeton de la reprise : l'ancienne Réponse reste remplacée", async (cause) => {
    const f = fluxControle();
    listerMessages.mockResolvedValue({
      items: [
        { id: "00000000-0000-4000-8000-000000000001", role: "utilisateur", contenu: "Question", statut: "ok", cree_le: "2026-11-14T10:00:00Z" },
        { id: ANCIEN, role: "assistant", contenu: "Ancienne réponse", statut: "ok", cree_le: "2026-11-14T10:00:01Z" },
      ],
    });
    regenererReponse.mockResolvedValue(f.flux);
    render(<VueSession sessionId={S} />);
    await screen.findByText("Ancienne réponse");
    act(() => void regenererDansSession(S, ANCIEN));
    await tick();
    await f.evenement("jeton", { texte: "Texte refusé" });
    await abandonner(f, cause);
    const envoi = lireEtatEnvoi().envois[0];
    attendreRetrait(envoi);
    expect(supplante(envoi)).toBe(true);
    expect(screen.queryByText("Ancienne réponse")).toBeNull();
  });

  it("un motif déjà reçu est conservé quand le flux est coupé après `retrait`", async () => {
    const f = fluxControle();
    await jusquAuPremierTexte(f);
    await f.evenement("etape", { etape: "reprise", decision: "cours" });
    await f.evenement("retrait", { message_id: MSG, motif: "contenu_non_conforme" });
    await f.fermer();
    expect(lireEtatEnvoi().envois[0]).toMatchObject({ retiree: true, motifRetrait: "contenu_non_conforme", codePanne: null });
  });

  it("régénération en reprise : l'ancienne Réponse reste remplacée, même texte vidé", () => {
    const etape = interpreterEvenement("etape", { etape: "reprise" });
    const envoi = { remplaceMessageId: MSG, codePanne: null, texte: "", retiree: false, fin: null, etapes: [etape] } as unknown as EnvoiLocal;
    expect(supplante(envoi)).toBe(true);
    expect(supplante({ ...envoi, etapes: [] })).toBe(false);
    expect(supplante({ ...envoi, codePanne: "FLUX_INTERROMPU" })).toBe(false);
  });
});
