import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi } from "@/lib/api/client";
import { MESSAGES_ERREURS, TEXTES_ACTIONS } from "@/lib/messages";

const listerMessages = vi.fn();
const creerSession = vi.fn();
const envoyerQuestion = vi.fn();
const regenererReponse = vi.fn();
const evaluerMessage = vi.fn();
vi.mock("@/lib/sessions/api", () => ({
  listerMessages: (...a: unknown[]) => listerMessages(...a),
  creerSession: (...a: unknown[]) => creerSession(...a),
  envoyerQuestion: (...a: unknown[]) => envoyerQuestion(...a),
  regenererReponse: (...a: unknown[]) => regenererReponse(...a),
  evaluerMessage: (...a: unknown[]) => evaluerMessage(...a),
}));

import type { MessageSession } from "@/lib/sessions/api";
import { DELAIS_RELECTURE_MS, reduireHistorique } from "@/lib/sessions/conversation";
import { regenererDansSession, reinitialiserEnvoi } from "@/lib/sessions/envoi";
import { ActionsReponse, texteACopier } from "./actions-reponse";
import { VueSession } from "./vue-session";

const S = "00000000-0000-4000-8000-00000000000a";
const idm = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const NOUVEAU = idm(90);

function msg(n: number, role: "utilisateur" | "assistant", contenu: string, extra: Record<string, unknown> = {}): MessageSession {
  return { id: idm(n), role, contenu, statut: "ok", cree_le: "2026-11-13T10:00:00Z", ...extra } as MessageSession;
}
const historique = (...items: MessageSession[]) => listerMessages.mockResolvedValue({ items });

const NOM = {
  copier: { name: TEXTES_ACTIONS.copier },
  regenerer: { name: TEXTES_ACTIONS.regenerer },
  utile: { name: TEXTES_ACTIONS.utile },
  peuUtile: { name: TEXTES_ACTIONS.peuUtile },
};
const bouton = (o: { name: string }) => screen.getByRole("button", o);
const rangees = () => screen.queryAllByRole("group", { name: TEXTES_ACTIONS.groupe });
const tick = (ms = 10) => act(() => new Promise<void>((r) => setTimeout(r, ms)));

function differe<T>() {
  let resoudre!: (v: T) => void;
  let rejeter!: (e: unknown) => void;
  const promesse = new Promise<T>((ok, ko) => {
    resoudre = ok;
    rejeter = ko;
  });
  return { promesse, resoudre, rejeter };
}

// Flux SSE pilotable depuis le test.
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
    fin: (extra: Record<string, unknown> = {}) =>
      evenement("fin", {
        message_id: NOUVEAU,
        statut: "ok",
        decision: "cours",
        issue: "ok",
        web_non_consulte: false,
        sujet_sensible: false,
        ...extra,
      }),
  };
}

function clipboard(valeur: unknown) {
  Object.defineProperty(navigator, "clipboard", { value: valeur, configurable: true });
}

beforeEach(() => {
  [listerMessages, creerSession, envoyerQuestion, regenererReponse, evaluerMessage].forEach((m) => m.mockReset());
  evaluerMessage.mockResolvedValue({ id: idm(2), evaluation: null });
  reinitialiserEnvoi();
  DELAIS_RELECTURE_MS.splice(0, DELAIS_RELECTURE_MS.length, 5, 5, 5); // relectures rapprochées en test
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  window.localStorage.clear();
  clipboard(undefined);
});
afterEach(() => {
  DELAIS_RELECTURE_MS.splice(0, DELAIS_RELECTURE_MS.length, 1000, 3000, 6000);
  cleanup();
  vi.useRealTimers();
  reinitialiserEnvoi();
  window.localStorage.clear();
  window.getSelection()?.removeAllRanges();
});

async function ouvrir() {
  render(<VueSession sessionId={S} />);
  await screen.findByRole("region", { name: "Conversation" });
}

describe("rangée d'actions : présence", () => {
  it("quatre boutons de 44 px sous une Réponse ok rechargée, avec nom accessible, infobulle et aria-pressed", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "Réponse complète."));
    await ouvrir();
    expect(rangees()).toHaveLength(1);
    const noms = within(rangees()[0]).getAllByRole("button").map((b) => b.getAttribute("aria-label"));
    expect(noms).toEqual([TEXTES_ACTIONS.copier, TEXTES_ACTIONS.regenerer, TEXTES_ACTIONS.utile, TEXTES_ACTIONS.peuUtile]);
    for (const b of within(rangees()[0]).getAllByRole("button")) {
      expect(b.className).toMatch(/min-h-touch/);
      expect(b.className).toMatch(/min-w-touch/);
      expect(b.className).toMatch(/text-ink-muted/);
      expect(b.getAttribute("data-infobulle")).toBe(b.getAttribute("aria-label")); // infobulle : même texte
      expect(b.className).toMatch(/focus-visible:after:block/); // infobulle aussi au clavier
      expect(b.className).not.toMatch(/(^|\s)(group-hover|opacity-0)/); // jamais uniquement au survol
    }
    expect(bouton(NOM.utile).getAttribute("aria-pressed")).toBe("false");
    expect(bouton(NOM.peuUtile).getAttribute("aria-pressed")).toBe("false");
    expect(bouton(NOM.copier).hasAttribute("aria-pressed")).toBe(false);
    // La rangée est dans l'article de la Réponse, sans texte ajouté.
    expect(screen.getAllByRole("article")[1].textContent).toBe("Réponse complète.");
  });

  it("AUCUNE_SOURCE_FIABLE : seul « Régénérer » est proposé (ni copie ni pouces)", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "", { issue: "AUCUNE_SOURCE_FIABLE" }));
    await ouvrir();
    expect(within(rangees()[0]).getAllByRole("button")).toHaveLength(1);
    expect(bouton(NOM.regenerer)).toBeTruthy();
    expect(screen.queryByRole("button", NOM.copier)).toBeNull();
    expect(screen.queryByRole("button", NOM.utile)).toBeNull();
  });

  it("Réponse « interrompue » : ni pouces ni copie, « Régénérer » seul", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "Début", { statut: "interrompue" }));
    await ouvrir();
    expect(within(rangees()[0]).getAllByRole("button")).toHaveLength(1);
    expect(bouton(NOM.regenerer)).toBeTruthy();
    expect(screen.queryByRole("button", NOM.utile)).toBeNull();
    expect(screen.queryByRole("button", NOM.peuUtile)).toBeNull();
  });

  // Story 5.8 (test adapté) : une Réponse retirée n'a plus de rangée d'actions (« Régénérer » n'est proposé par aucun bandeau).
  it("Réponse « retiree » : aucune rangée d'actions (ni pouces, ni copie, ni « Régénérer »)", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "", { statut: "retiree", motif_retrait: "sources_insuffisantes" }));
    await ouvrir();
    expect(rangees()).toHaveLength(0);
    for (const n of [NOM.regenerer, NOM.copier, NOM.utile, NOM.peuUtile]) expect(screen.queryByRole("button", n)).toBeNull();
  });

  it("Réponse « erreur » : ni pouces ni copie, ni icône « Régénérer » : « Renvoyer » est la seule action (story 3.13b)", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "Début", { statut: "erreur" }));
    await ouvrir();
    expect(rangees()).toHaveLength(0);
    expect(screen.queryByRole("button", NOM.regenerer)).toBeNull();
    expect(screen.getAllByRole("button", { name: "Renvoyer" })).toHaveLength(1);
  });

  it("« Régénérer » absent sauf sous la dernière Réponse ; copie et pouces restent sur les autres", async () => {
    historique(msg(1, "utilisateur", "Q1"), msg(2, "assistant", "R1"), msg(3, "utilisateur", "Q2"), msg(4, "assistant", "R2"));
    await ouvrir();
    expect(rangees()).toHaveLength(2);
    expect(screen.getAllByRole("button", NOM.regenerer)).toHaveLength(1);
    expect(within(rangees()[0]).queryByRole("button", NOM.regenerer)).toBeNull();
    expect(within(rangees()[0]).getAllByRole("button")).toHaveLength(3);
    expect(within(rangees()[1]).getByRole("button", NOM.regenerer)).toBeTruthy();
  });

  it("cachée pendant la génération d'une nouvelle question, de retour à la fin avec « Régénérer » sur la nouvelle seule", async () => {
    historique(msg(1, "utilisateur", "Q1"), msg(2, "assistant", "R1"));
    await ouvrir();
    const f = fluxControle();
    envoyerQuestion.mockResolvedValue(f.flux);
    fireEvent.change(screen.getByRole("textbox", { name: "Votre question" }), { target: { value: "Q2" } });
    fireEvent.click(screen.getByRole("button", { name: "Envoyer la question" }));
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalled());
    expect(rangees()).toHaveLength(0); // aussi sous l'ancienne Réponse
    await f.jeton("R2 en cours");
    expect(rangees()).toHaveLength(0);
    await f.fin();
    await waitFor(() => expect(rangees()).toHaveLength(2));
    expect(screen.getAllByRole("button", NOM.regenerer)).toHaveLength(1);
    expect(within(rangees()[1]).getByRole("button", NOM.regenerer)).toBeTruthy();
  });
});

describe("copier", () => {
  const CONTENU = "Le **TCP** est fiable [1]. Voir `t[1]` et [2024] ou [0, 1].\n\n```\nx[1]\n```\n";

  it("texteACopier retire les marqueurs reconnus, jamais ceux du code ni les faux positifs", () => {
    expect(texteACopier(CONTENU)).toBe("Le **TCP** est fiable. Voir `t[1]` et [2024] ou [0, 1].\n\n```\nx[1]\n```");
    expect(texteACopier("a [1][2] b [3, 4]. c")).toBe("a b. c");
  });

  it("place le Markdown sans marqueurs dans le presse-papiers, toast « Copié » (role=status), coche 1,5 s", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", CONTENU));
    await ouvrir();
    const ecrire = vi.fn().mockResolvedValue(undefined);
    clipboard({ writeText: ecrire });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    const copier = bouton(NOM.copier);
    expect(copier.querySelector("svg.lucide-copy")).not.toBeNull();
    await act(async () => {
      fireEvent.click(copier);
    });
    expect(ecrire).toHaveBeenCalledWith("Le **TCP** est fiable. Voir `t[1]` et [2024] ou [0, 1].\n\n```\nx[1]\n```");
    expect(screen.getAllByRole("status").some((e) => e.textContent === TEXTES_ACTIONS.copie)).toBe(true);
    expect(copier.querySelector("svg.lucide-check")).not.toBeNull();
    expect(copier.getAttribute("aria-label")).toBe(TEXTES_ACTIONS.copier);
    act(() => {
      vi.advanceTimersByTime(1499);
    });
    expect(copier.querySelector("svg.lucide-check")).not.toBeNull();
    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(copier.querySelector("svg.lucide-copy")).not.toBeNull();
  });

  it.each([
    ["API absente", undefined],
    ["API refusée", { writeText: () => Promise.reject(new Error("refusé")) }],
  ])("%s : texte sélectionné en repli et toast d'erreur", async (_nom, api) => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "Texte à sélectionner."));
    await ouvrir();
    clipboard(api);
    const copier = bouton(NOM.copier);
    copier.focus();
    await act(async () => {
      fireEvent.click(copier);
    });
    expect(screen.getAllByRole("status").some((e) => e.textContent === "Copie impossible. Sélectionnez le texte à la main.")).toBe(true);
    expect(window.getSelection()?.toString()).toContain("Texte à sélectionner.");
    expect(copier.querySelector("svg.lucide-check")).toBeNull();
    expect(document.activeElement).toBe(copier); // focus conservé
  });
});

describe("pouces", () => {
  const ID = idm(2);
  beforeEach(() => historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "R")));

  it("état optimiste immédiat, PUT, bascule au second appui (null), exclusivité", async () => {
    await ouvrir();
    const envoi = differe<unknown>();
    evaluerMessage.mockReturnValueOnce(envoi.promesse);
    fireEvent.click(bouton(NOM.utile));
    // Immédiat : avant la réponse du serveur.
    expect(bouton(NOM.utile).getAttribute("aria-pressed")).toBe("true");
    expect(bouton(NOM.utile).className).toMatch(/text-accent-ink/);
    expect(bouton(NOM.peuUtile).getAttribute("aria-pressed")).toBe("false");
    await waitFor(() => expect(evaluerMessage).toHaveBeenCalledWith(S, ID, "positive"));
    await act(async () => envoi.resoudre({ id: ID, evaluation: "positive" }));

    fireEvent.click(bouton(NOM.peuUtile));
    expect(bouton(NOM.utile).getAttribute("aria-pressed")).toBe("false");
    expect(bouton(NOM.peuUtile).getAttribute("aria-pressed")).toBe("true");
    await waitFor(() => expect(evaluerMessage).toHaveBeenLastCalledWith(S, ID, "negative"));

    fireEvent.click(bouton(NOM.peuUtile)); // bascule : retire
    expect(bouton(NOM.peuUtile).getAttribute("aria-pressed")).toBe("false");
    await waitFor(() => expect(evaluerMessage).toHaveBeenLastCalledWith(S, ID, null));
    expect(evaluerMessage).toHaveBeenCalledTimes(3);
  });

  it("l'évaluation rechargée est affichée et le même pouce la retire", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "R", { evaluation: "positive" }));
    await ouvrir();
    expect(bouton(NOM.utile).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(bouton(NOM.utile));
    expect(bouton(NOM.utile).getAttribute("aria-pressed")).toBe("false");
    await waitFor(() => expect(evaluerMessage).toHaveBeenCalledWith(S, ID, null));
  });

  it("échec : retour à la valeur précédente avec un message annoncé (role=status), focus conservé", async () => {
    await ouvrir();
    evaluerMessage.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    const pouce = bouton(NOM.utile);
    pouce.focus();
    fireEvent.click(pouce);
    expect(pouce.getAttribute("aria-pressed")).toBe("true");
    await waitFor(() => expect(pouce.getAttribute("aria-pressed")).toBe("false"));
    expect(screen.getAllByRole("status").some((e) => e.textContent === TEXTES_ACTIONS.evaluationEchec)).toBe(true);
    expect(document.activeElement).toBe(pouce);
  });

  it("échec connu (409) : message du code ; revient à l'évaluation confirmée, pas à vide", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "R", { evaluation: "negative" }));
    await ouvrir();
    evaluerMessage.mockRejectedValueOnce(new ErreurApi("REGENERATION_IMPOSSIBLE", 409));
    fireEvent.click(bouton(NOM.utile));
    await waitFor(() => expect(bouton(NOM.peuUtile).getAttribute("aria-pressed")).toBe("true"));
    expect(bouton(NOM.utile).getAttribute("aria-pressed")).toBe("false");
    expect(screen.getAllByRole("status").some((e) => e.textContent === MESSAGES_ERREURS.REGENERATION_IMPOSSIBLE)).toBe(true);
  });

  it("appuis rapides : requêtes sérialisées dans l'ordre, valeur finale cohérente (idempotent)", async () => {
    await ouvrir();
    const premiere = differe<unknown>();
    evaluerMessage.mockReturnValueOnce(premiere.promesse);
    fireEvent.click(bouton(NOM.utile));
    fireEvent.click(bouton(NOM.utile));
    expect(bouton(NOM.utile).getAttribute("aria-pressed")).toBe("false");
    await tick();
    expect(evaluerMessage).toHaveBeenCalledTimes(1); // la seconde attend la première
    await act(async () => premiere.resoudre({ id: ID, evaluation: "positive" }));
    await waitFor(() => expect(evaluerMessage).toHaveBeenCalledTimes(2));
    expect(evaluerMessage.mock.calls.map((c) => c[2])).toEqual(["positive", null]);
    expect(bouton(NOM.utile).getAttribute("aria-pressed")).toBe("false");
  });
});

describe("régénération", () => {
  async function regenererDepuisHistorique(f: ReturnType<typeof fluxControle>) {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "Ancienne réponse.", { evaluation: "positive" }));
    await ouvrir();
    regenererReponse.mockResolvedValue(f.flux);
    expect(bouton(NOM.utile).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(bouton(NOM.regenerer));
    await waitFor(() => expect(regenererReponse).toHaveBeenCalledTimes(1));
  }

  it("POST regenerate ; ancienne visible jusqu'au premier jeton puis remplacée à la même place ; actions remises à zéro", async () => {
    const f = fluxControle();
    await regenererDepuisHistorique(f);
    expect(regenererReponse.mock.calls[0][0]).toBe(S);
    expect(regenererReponse.mock.calls[0][1]).toBe(idm(2));
    expect(envoyerQuestion).not.toHaveBeenCalled();
    // Génération : rangée cachée, bouton Stop à la place de l'envoi (story 3.13), ancienne Réponse toujours là.
    expect(rangees()).toHaveLength(0);
    expect(screen.queryByRole("button", { name: "Envoyer la question" })).toBeNull();
    expect(screen.getByRole("button", { name: "Arrêter la génération" })).toBeTruthy();
    expect(screen.getByText("Ancienne réponse.")).toBeTruthy();
    await f.evenement("etape", { etape: "recherche", nb_documents: 2 });
    expect(screen.getByText("Ancienne réponse.")).toBeTruthy();
    // Aucune nouvelle question affichée.
    expect(screen.getAllByRole("article").filter((a) => a.getAttribute("aria-label") === "Votre question")).toHaveLength(1);

    await f.jeton("Nouvelle réponse.");
    await waitFor(() => expect(screen.queryByText("Ancienne réponse.")).toBeNull());
    await screen.findByText("Nouvelle réponse.");
    const articles = screen.getAllByRole("article").map((a) => a.getAttribute("aria-label"));
    expect(articles).toEqual(["Votre question", "Réponse de Ragsco"]);
    expect(rangees()).toHaveLength(0); // encore en génération

    await f.fin();
    await waitFor(() => expect(rangees()).toHaveLength(1));
    expect(bouton(NOM.utile).getAttribute("aria-pressed")).toBe("false"); // évaluation vide
    expect(bouton(NOM.peuUtile).getAttribute("aria-pressed")).toBe("false");
    expect(screen.getAllByRole("article")).toHaveLength(2);

    // La nouvelle Réponse est évaluée et régénérée par SON identifiant.
    fireEvent.click(bouton(NOM.utile));
    await waitFor(() => expect(evaluerMessage).toHaveBeenCalledWith(S, NOUVEAU, "positive"));
  });

  it("la nouvelle Réponse peut à son tour être régénérée (cible = son identifiant)", async () => {
    const f = fluxControle();
    await regenererDepuisHistorique(f);
    await f.jeton("Deux.");
    await f.fin();
    await waitFor(() => expect(rangees()).toHaveLength(1));
    const f2 = fluxControle();
    regenererReponse.mockResolvedValue(f2.flux);
    fireEvent.click(bouton(NOM.regenerer));
    await waitFor(() => expect(regenererReponse).toHaveBeenCalledTimes(2));
    expect(regenererReponse.mock.calls[1][1]).toBe(NOUVEAU);
    await f2.jeton("Trois.");
    await screen.findByText("Trois.");
    expect(screen.queryByText("Deux.")).toBeNull();
    expect(screen.queryByText("Ancienne réponse.")).toBeNull();
  });

  it("échec (erreur dans le flux) : l'ancienne reste visible et le message d'erreur s'affiche à la place de la nouvelle", async () => {
    const f = fluxControle();
    await regenererDepuisHistorique(f);
    await f.jeton("Début perdu");
    await f.evenement("erreur", { type: "panne", code: "FOURNISSEUR_IA_INDISPONIBLE" });
    expect((await screen.findByRole("alert")).textContent).toContain(MESSAGES_ERREURS.FOURNISSEUR_IA_INDISPONIBLE);
    expect(screen.getByText("Ancienne réponse.")).toBeTruthy();
    expect(screen.queryByText(/Début perdu/)).toBeNull(); // l'erreur remplace la nouvelle Réponse
    // L'ancienne retrouve ses actions (« Régénérer » possible), son évaluation est intacte.
    await waitFor(() => expect(rangees()).toHaveLength(1));
    expect(bouton(NOM.utile).getAttribute("aria-pressed")).toBe("true");
    expect(bouton(NOM.regenerer)).toBeTruthy();
  });

  it("échec avec message erreur plus récent côté serveur : historique relu, une seule erreur, « Régénérer » cible ce message", async () => {
    const f = fluxControle();
    await regenererDepuisHistorique(f);
    historique(
      msg(1, "utilisateur", "Q"),
      msg(2, "assistant", "Ancienne réponse."),
      msg(3, "assistant", "", { statut: "erreur" }),
    );
    await f.evenement("erreur", { type: "panne", code: "FOURNISSEUR_IA_INDISPONIBLE" });
    await waitFor(() => expect(listerMessages).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getAllByRole("alert")).toHaveLength(1));
    expect(screen.getByText("Ancienne réponse.")).toBeTruthy();
    await waitFor(() => expect(rangees()).toHaveLength(1));
    const f2 = fluxControle();
    regenererReponse.mockResolvedValue(f2.flux);
    fireEvent.click(bouton({ name: "Renvoyer" }));
    await waitFor(() => expect(regenererReponse).toHaveBeenCalledTimes(2));
    expect(regenererReponse.mock.calls[1][1]).toBe(idm(3));
  });

  it.each([
    ["REGENERATION_IMPOSSIBLE", 409],
    ["MESSAGE_INTROUVABLE", 404],
    ["FOURNISSEUR_IA_INDISPONIBLE", 503],
  ])("erreur avant le flux (%s) : message du code, conversation intacte", async (code, statut) => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "Ancienne réponse."));
    await ouvrir();
    regenererReponse.mockRejectedValue(new ErreurApi(code, statut));
    fireEvent.click(bouton(NOM.regenerer));
    const alerte = await screen.findByRole("alert");
    expect(alerte.textContent).toContain(MESSAGES_ERREURS[code as keyof typeof MESSAGES_ERREURS]);
    expect(screen.getByText("Ancienne réponse.")).toBeTruthy();
    expect(screen.getByRole("textbox", { name: "Votre question" })).toBeTruthy();
    await waitFor(() => expect(rangees()).toHaveLength(1));
  });

  it("un nouvel essai remplace l'erreur précédente", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "Ancienne réponse."));
    await ouvrir();
    regenererReponse.mockRejectedValueOnce(new ErreurApi("FOURNISSEUR_IA_INDISPONIBLE", 503));
    fireEvent.click(bouton(NOM.regenerer));
    await screen.findByRole("alert");
    const f = fluxControle();
    regenererReponse.mockResolvedValue(f.flux);
    fireEvent.click(await screen.findByRole("button", NOM.regenerer));
    await waitFor(() => expect(regenererReponse).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("double clic : un seul POST (le flux en cours refuse le second)", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "Ancienne réponse."));
    await ouvrir();
    regenererReponse.mockResolvedValue(fluxControle().flux);
    const bt = bouton(NOM.regenerer);
    fireEvent.click(bt);
    fireEvent.click(bt);
    let second: unknown;
    act(() => {
      second = regenererDansSession(S, idm(2));
    });
    await tick();
    expect(regenererReponse).toHaveBeenCalledTimes(1);
    expect(second).toEqual({ ok: false, code: "ENVOI_EN_COURS" });
  });

  it("Réponse sans source fiable rechargée : « Régénérer » appelle la route puis remplace l'aveu", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "", { issue: "AUCUNE_SOURCE_FIABLE" }));
    await ouvrir();
    const f = fluxControle();
    regenererReponse.mockResolvedValue(f.flux);
    fireEvent.click(bouton(NOM.regenerer));
    await waitFor(() => expect(regenererReponse).toHaveBeenCalledTimes(1));
    expect(screen.getByText(MESSAGES_ERREURS.AUCUNE_SOURCE_FIABLE)).toBeTruthy();
    await f.jeton("Cette fois, une réponse.");
    await screen.findByText("Cette fois, une réponse.");
    expect(screen.queryByText(MESSAGES_ERREURS.AUCUNE_SOURCE_FIABLE)).toBeNull();
  });

  it("citations, chips et panneau fonctionnent pour la nouvelle Réponse", async () => {
    const f = fluxControle();
    await regenererDepuisHistorique(f);
    await f.evenement("sources", {
      message_id: NOUVEAU,
      cours: [
        {
          id: idm(70),
          ordre: 1,
          type: "cours",
          titre: "Réseaux",
          page_ou_section: "12",
          extrait: "Le TCP établit une connexion.",
          document_id: idm(71),
          nom_document: "Réseaux",
        },
      ],
      web: [],
    });
    await f.jeton("Le TCP est fiable [1].");
    await f.fin();
    const citation = await screen.findByRole("button", { name: /Source 1/ });
    fireEvent.click(citation);
    expect(await screen.findByText("Le TCP établit une connexion.")).toBeTruthy();
  });
});

describe("historique : une seule Réponse par question", () => {
  it("reduireHistorique : dernière ok + erreur plus récente, chaîne d'erreurs, erreur seule, dernière non erreur", () => {
    const q = msg(1, "utilisateur", "Q");
    const a = msg(2, "assistant", "A");
    const b = msg(3, "assistant", "", { statut: "erreur" });
    const c = msg(4, "assistant", "", { statut: "erreur" });
    const r1 = reduireHistorique([q, a, b, c]).elements;
    expect(r1).toHaveLength(2);
    expect(r1[1]).toMatchObject({ type: "reponse", erreurApres: true, ids: [a.id, b.id, c.id] });
    expect((r1[1] as { message: MessageSession }).message.id).toBe(a.id);
    const r2 = reduireHistorique([q, b]).elements[1];
    expect(r2).toMatchObject({ erreurApres: false });
    const r3 = reduireHistorique([q, a, msg(5, "assistant", "N")]).elements[1] as { message: MessageSession; erreurApres: boolean };
    expect(r3.message.id).toBe(idm(5));
    expect(r3.erreurApres).toBe(false);
  });

  it("A ok, B erreur, C erreur : seule A est affichée avec un message d'erreur ; « Régénérer » cible C", async () => {
    historique(
      msg(1, "utilisateur", "Q"),
      msg(2, "assistant", "Réponse valide."),
      msg(3, "assistant", "Texte de B", { statut: "erreur" }),
      msg(4, "assistant", "Texte de C", { statut: "erreur" }),
    );
    await ouvrir();
    expect(screen.getByText("Réponse valide.")).toBeTruthy();
    expect(screen.queryByText("Texte de B")).toBeNull();
    expect(screen.queryByText("Texte de C")).toBeNull();
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(screen.getAllByRole("article")).toHaveLength(2);
    // A garde ses pouces (évaluation de A) et la régénération vise le dernier message de la Session (C).
    expect(bouton(NOM.utile)).toBeTruthy();
    regenererReponse.mockResolvedValue(fluxControle().flux);
    fireEvent.click(bouton({ name: "Renvoyer" }));
    await waitFor(() => expect(regenererReponse).toHaveBeenCalledTimes(1));
    expect(regenererReponse.mock.calls[0][1]).toBe(idm(4));
  });

  it("une conversation rechargée après régénération n'affiche que la nouvelle", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(5, "assistant", "Version régénérée."));
    await ouvrir();
    expect(screen.getAllByRole("article")).toHaveLength(2);
    expect(screen.getByText("Version régénérée.")).toBeTruthy();
    expect(screen.queryByText("Ancienne réponse.")).toBeNull();
  });
});

describe("envoi puis régénération dans une Session neuve", () => {
  it("la Réponse envoyée en direct a ses actions ; la régénérer la remplace et garde la question", async () => {
    historique();
    const f = fluxControle();
    envoyerQuestion.mockResolvedValue(f.flux);
    await ouvrir();
    fireEvent.change(screen.getByRole("textbox", { name: "Votre question" }), { target: { value: "Ma question" } });
    fireEvent.click(screen.getByRole("button", { name: "Envoyer la question" }));
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalled());
    await f.jeton("Première version.");
    await f.fin();
    await waitFor(() => expect(rangees()).toHaveLength(1));
    const f2 = fluxControle();
    regenererReponse.mockResolvedValue(f2.flux);
    fireEvent.click(bouton(NOM.regenerer));
    await waitFor(() => expect(regenererReponse).toHaveBeenCalledWith(S, NOUVEAU, expect.anything()));
    await f2.jeton("Seconde version.");
    await screen.findByText("Seconde version.");
    expect(screen.queryByText("Première version.")).toBeNull();
    expect(screen.getByText("Ma question")).toBeTruthy();
    expect(screen.getAllByRole("article")).toHaveLength(2);
  });
});

describe("relecture après régénération échouée (tentatives)", () => {
  async function echouer(f: ReturnType<typeof fluxControle>) {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "Ancienne réponse."));
    await ouvrir();
    regenererReponse.mockResolvedValue(f.flux);
    fireEvent.click(bouton(NOM.regenerer));
    await waitFor(() => expect(regenererReponse).toHaveBeenCalledTimes(1));
  }
  const AVEC_ERREUR = [msg(1, "utilisateur", "Q"), msg(2, "assistant", "Ancienne réponse."), msg(3, "assistant", "", { statut: "erreur" })];

  it("relecture en échec puis succès : nouvel essai, historique adopté, une seule erreur, « Régénérer » vise le message erreur", async () => {
    const f = fluxControle();
    await echouer(f);
    listerMessages.mockReset();
    listerMessages.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503)).mockResolvedValue({ items: AVEC_ERREUR });
    await f.evenement("erreur", { type: "panne", code: "FOURNISSEUR_IA_INDISPONIBLE" });
    await waitFor(() => expect(listerMessages).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getAllByRole("alert")).toHaveLength(1));
    const f2 = fluxControle();
    regenererReponse.mockResolvedValue(f2.flux);
    fireEvent.click(await screen.findByRole("button", { name: "Renvoyer" }));
    await waitFor(() => expect(regenererReponse).toHaveBeenCalledTimes(2));
    expect(regenererReponse.mock.calls[1][1]).toBe(idm(3));
  });

  it("rien de plus récent au premier essai (serveur pas encore à jour) : nouvel essai espacé", async () => {
    const f = fluxControle();
    await echouer(f);
    listerMessages.mockReset();
    listerMessages
      .mockResolvedValueOnce({ items: [msg(1, "utilisateur", "Q"), msg(2, "assistant", "Ancienne réponse.")] })
      .mockResolvedValue({ items: AVEC_ERREUR });
    await f.evenement("erreur", { type: "panne", code: "FOURNISSEUR_IA_INDISPONIBLE" });
    await waitFor(() => expect(listerMessages).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getAllByRole("alert")).toHaveLength(1));
    await tick(30);
    expect(listerMessages).toHaveBeenCalledTimes(2); // arrêt après adoption
  });

  it("409 de « Régénérer » sur message périmé : relecture, message clair, cible mise à jour", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "Ancienne réponse."));
    await ouvrir();
    regenererReponse.mockRejectedValueOnce(new ErreurApi("REGENERATION_IMPOSSIBLE", 409));
    listerMessages.mockResolvedValue({ items: AVEC_ERREUR });
    fireEvent.click(bouton(NOM.regenerer));
    await waitFor(() => expect(listerMessages).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.getAllByRole("alert").some((a) => a.textContent?.includes("Votre question est conservée"))).toBe(true));
    regenererReponse.mockResolvedValue(fluxControle().flux);
    fireEvent.click(await screen.findByRole("button", { name: "Renvoyer" }));
    await waitFor(() => expect(regenererReponse).toHaveBeenCalledTimes(2));
    expect(regenererReponse.mock.calls[1][1]).toBe(idm(3));
  });
});

describe("persistance de l'évaluation et parité de la rangée", () => {
  it("👍 sur R1, nouvelle question, fin de génération : R1 garde son pouce (aria-pressed)", async () => {
    historique(msg(1, "utilisateur", "Q1"), msg(2, "assistant", "R1"));
    await ouvrir();
    fireEvent.click(bouton(NOM.utile));
    await waitFor(() => expect(evaluerMessage).toHaveBeenCalledWith(S, idm(2), "positive"));
    const f = fluxControle();
    envoyerQuestion.mockResolvedValue(f.flux);
    fireEvent.change(screen.getByRole("textbox", { name: "Votre question" }), { target: { value: "Q2" } });
    fireEvent.click(screen.getByRole("button", { name: "Envoyer la question" }));
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalled());
    expect(rangees()).toHaveLength(0);
    await f.jeton("R2");
    await f.fin();
    await waitFor(() => expect(rangees()).toHaveLength(2));
    expect(within(rangees()[0]).getByRole("button", NOM.utile).getAttribute("aria-pressed")).toBe("true");
    expect(within(rangees()[1]).getByRole("button", NOM.utile).getAttribute("aria-pressed")).toBe("false");
    // Réponse locale (R2) : son évaluation survit aussi à une génération.
    fireEvent.click(within(rangees()[1]).getByRole("button", NOM.peuUtile));
    const f2 = fluxControle();
    regenererReponse.mockResolvedValue(f2.flux);
    fireEvent.click(within(rangees()[1]).getByRole("button", NOM.regenerer));
    await f2.jeton("R2 bis");
    await f2.fin({ message_id: idm(91) });
    await waitFor(() => expect(rangees()).toHaveLength(2));
    expect(within(rangees()[0]).getByRole("button", NOM.utile).getAttribute("aria-pressed")).toBe("true");
  });

  it("même rangée (mêmes boutons, mêmes noms) pour une Réponse en direct et rechargée", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "R"));
    await ouvrir();
    const noms = () => within(rangees()[0]).getAllByRole("button").map((b) => b.getAttribute("aria-label"));
    const rechargee = noms();
    cleanup();
    reinitialiserEnvoi();
    historique();
    const f = fluxControle();
    envoyerQuestion.mockResolvedValue(f.flux);
    await ouvrir();
    fireEvent.change(screen.getByRole("textbox", { name: "Votre question" }), { target: { value: "Q" } });
    fireEvent.click(screen.getByRole("button", { name: "Envoyer la question" }));
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalled());
    await f.jeton("R");
    await f.fin();
    await waitFor(() => expect(rangees()).toHaveLength(1));
    expect(noms()).toEqual(rechargee);
  });
});

describe("évaluation : rafale, codes", () => {
  beforeEach(() => historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "R")));

  it("CONNEXION_EXPIREE sur le PUT : retour en arrière sans toast", async () => {
    await ouvrir();
    evaluerMessage.mockRejectedValueOnce(new ErreurApi("CONNEXION_EXPIREE", 401));
    fireEvent.click(bouton(NOM.utile));
    await waitFor(() => expect(bouton(NOM.utile).getAttribute("aria-pressed")).toBe("false"));
    expect(screen.getAllByRole("status").every((e) => e.textContent === "")).toBe(true);
  });

  it("rafale en échec : état rétabli et un seul toast (le dernier)", async () => {
    await ouvrir();
    evaluerMessage.mockRejectedValue(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    fireEvent.click(bouton(NOM.utile));
    fireEvent.click(bouton(NOM.peuUtile));
    await waitFor(() => expect(evaluerMessage).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(bouton(NOM.peuUtile).getAttribute("aria-pressed")).toBe("false"));
    expect(bouton(NOM.utile).getAttribute("aria-pressed")).toBe("false");
    expect(screen.getAllByRole("status").filter((e) => e.textContent === TEXTES_ACTIONS.evaluationEchec)).toHaveLength(1);
  });

  it("404 sur le PUT : conversation relue", async () => {
    await ouvrir();
    evaluerMessage.mockRejectedValueOnce(new ErreurApi("MESSAGE_INTROUVABLE", 404));
    fireEvent.click(bouton(NOM.utile));
    await waitFor(() => expect(listerMessages).toHaveBeenCalledTimes(2));
    expect(screen.getAllByRole("status").some((e) => e.textContent === MESSAGES_ERREURS.MESSAGE_INTROUVABLE)).toBe(true);
  });
});

describe("réponses vides, focus, copie vide, infobulle", () => {
  it("erreur vide : message d'erreur et « Régénérer » ; interrompue vide : mention et « Régénérer » ; ok vide : rien", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "", { statut: "erreur" }));
    await ouvrir();
    expect(screen.getByRole("alert").textContent).toContain("Votre question est conservée");
    expect(bouton({ name: "Renvoyer" })).toBeTruthy();
    cleanup();
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "", { statut: "interrompue" }));
    await ouvrir();
    expect(screen.getByText(TEXTES_ACTIONS.reponseInterrompue)).toBeTruthy();
    expect(bouton(NOM.regenerer)).toBeTruthy();
    cleanup();
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", ""));
    await ouvrir();
    expect(screen.getAllByRole("article")).toHaveLength(1);
    expect(rangees()).toHaveLength(0);
  });

  it("focus : sur le titre pendant la génération, puis sur le premier bouton de la nouvelle rangée", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "Ancienne réponse."));
    await ouvrir();
    const f = fluxControle();
    regenererReponse.mockResolvedValue(f.flux);
    bouton(NOM.regenerer).focus();
    fireEvent.click(bouton(NOM.regenerer));
    await waitFor(() => expect(regenererReponse).toHaveBeenCalled());
    expect(document.activeElement?.tagName).toBe("H1");
    await f.jeton("Nouvelle.");
    await f.fin();
    await waitFor(() => expect(rangees()).toHaveLength(1));
    expect(document.activeElement).toBe(bouton(NOM.copier));
  });

  it("régénération refusée ({ok:false}) : focus conservé sur le bouton et message du code annoncé", () => {
    const surRegenerer = vi.fn().mockReturnValue({ ok: false, code: "ENVOI_EN_COURS" });
    render(<ActionsReponse sessionId={S} messageId={idm(2)} texte="R" complete cibleRegeneration={idm(2)} surRegenerer={surRegenerer} />);
    const b = bouton(NOM.regenerer);
    b.focus();
    fireEvent.click(b);
    expect(surRegenerer).toHaveBeenCalledWith(idm(2));
    expect(document.activeElement).toBe(b);
    expect(screen.getAllByRole("status").some((e) => e.textContent === MESSAGES_ERREURS.ENVOI_EN_COURS)).toBe(true);
  });

  it("copie : jamais « Copié » pour un texte vide (seulement des marqueurs) ; liens et code indenté protégés", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "[1]"));
    await ouvrir();
    const ecrire = vi.fn().mockResolvedValue(undefined);
    clipboard({ writeText: ecrire });
    await act(async () => {
      fireEvent.click(bouton(NOM.copier));
    });
    expect(ecrire).not.toHaveBeenCalled();
    const statuts = screen.getAllByRole("status").map((e) => e.textContent);
    expect(statuts).not.toContain(TEXTES_ACTIONS.copie);
    expect(statuts).toContain(TEXTES_ACTIONS.copieImpossible);
    expect(texteACopier("Texte [1].\n\n    code [1]\n\nSuite [voir [2]](http://x.fr) et ![i [3]](http://y.fr) fin [4]")).toBe(
      "Texte.\n\n    code [1]\n\nSuite [voir [2]](http://x.fr) et ![i [3]](http://y.fr) fin",
    );
  });

  it("infobulle : fermée par Échap pendant le survol, de retour après la sortie ; hover seulement (tactile)", async () => {
    historique(msg(1, "utilisateur", "Q"), msg(2, "assistant", "R"));
    await ouvrir();
    const b = bouton(NOM.copier);
    expect(b.className).toMatch(/hover:after:block/);
    expect(b.className).not.toMatch(/pointer-events-none/); // survolable
    fireEvent.mouseEnter(b);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(b.className).not.toMatch(/hover:after:block/);
    expect(b.className).not.toMatch(/focus-visible:after:block/);
    fireEvent.mouseLeave(b);
    expect(b.className).toMatch(/hover:after:block/);
  });
});
