import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi } from "@/lib/api/client";
import { MESSAGES_ERREURS, TEXTES_PANNES, TEXTES_PII } from "@/lib/messages";
import { reinitialiserCouches } from "@/lib/couches";
import { attacherSession, definirDelaiAdoption, lireEtatEnvoi, reinitialiserEnvoi } from "@/lib/sessions/envoi";

// Story 5.4 : confirmation d'envoi d'une question contenant des données personnelles (422 PII_CONFIRMATION_REQUISE).

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), usePathname: () => "/accueil" }));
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

import { AccueilConnecte } from "./accueil-connecte";
import { VueSession } from "./vue-session";

const A = "00000000-0000-4000-8000-00000000000a";
const QUESTION = "Ma carte 4111 1111 1111 1111 est bloquée, que faire ?";
const TEXTE_DIALOGUE = "Votre message semble contenir des données personnelles. Voulez-vous vraiment l'envoyer ?";

const champ = () => screen.getByRole("textbox", { name: "Votre question" }) as HTMLTextAreaElement;
const envoyerBtn = () => screen.getByRole("button", { name: "Envoyer la question" });
const saisir = (v: string) => fireEvent.change(champ(), { target: { value: v } });
const dialogue = () => screen.queryByRole("alertdialog");
const tick = (ms = 10) => act(() => new Promise<void>((r) => setTimeout(r, ms)));

function fluxOuvert() {
  return new ReadableStream<Uint8Array>({ start() {} });
}

beforeEach(() => {
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  for (const m of [creerSession, envoyerQuestion, listerMessages]) m.mockReset();
  listerMessages.mockResolvedValue({ items: [] });
  reinitialiserEnvoi();
  reinitialiserCouches();
  window.localStorage.clear();
});
afterEach(() => {
  cleanup();
  reinitialiserEnvoi();
  reinitialiserCouches();
  window.localStorage.clear();
});

/** Page de Session ouverte, question envoyée : le serveur demande une confirmation (puis `suite` répond à l'envoi confirmé). */
async function envoyerAvecPii(suite: () => unknown = () => fluxOuvert()) {
  envoyerQuestion.mockRejectedValueOnce(new ErreurApi("PII_CONFIRMATION_REQUISE", 422));
  envoyerQuestion.mockImplementation(async () => suite());
  render(<VueSession sessionId={A} />);
  await waitFor(() => expect(envoyerBtn().getAttribute("aria-disabled")).toBe("true"));
  saisir(QUESTION);
  await waitFor(() => expect(envoyerBtn().getAttribute("aria-disabled")).toBeNull());
  fireEvent.click(envoyerBtn());
  return screen.findByRole("alertdialog");
}

describe("dialogue de confirmation", () => {
  it("s'ouvre avec le texte lu dans lib/messages, deux boutons de 44 px, focus sur « Modifier », annoncé avec titre et description", async () => {
    const d = await envoyerAvecPii();
    expect(MESSAGES_ERREURS.PII_CONFIRMATION_REQUISE).toBe(TEXTE_DIALOGUE);
    const titre = within(d).getByRole("heading", { name: TEXTES_PII.titre });
    expect(d.getAttribute("aria-labelledby")).toBe(titre.id);
    const description = document.getElementById(d.getAttribute("aria-describedby") ?? "");
    expect(description?.textContent).toBe(TEXTE_DIALOGUE);
    const modifier = within(d).getByRole("button", { name: "Modifier" });
    const envoyer = within(d).getByRole("button", { name: "Envoyer quand même" });
    expect(document.activeElement).toBe(modifier); // focus par défaut
    expect(Array.from(d.querySelectorAll("button"))).toEqual([modifier, envoyer]); // action principale à droite
    for (const b of [modifier, envoyer]) expect(b.className).toContain("min-h-touch");
    expect(envoyer.className).not.toMatch(/danger/); // action principale unique, pas de rouge
    expect(d.getAttribute("aria-modal")).toBe("true");
  });

  it("dialogue modal sous document.body : rôle, ordre des boutons, focus ; feuille du bas sous 821 px (classes en complément)", async () => {
    const d = await envoyerAvecPii();
    expect(d.getAttribute("role")).toBe("alertdialog");
    expect(d.getAttribute("aria-modal")).toBe("true");
    expect(d.closest("body")).toBe(document.body);
    const boutons = within(d).getAllByRole("button");
    expect(boutons.map((b) => b.textContent)).toEqual(["Modifier", "Envoyer quand même"]);
    expect(document.activeElement).toBe(boutons[0]);
    // Complément (non vérifiable en jsdom autrement) : feuille du bas sous 821 px, centré au-dessus.
    const voile = d.parentElement as HTMLElement;
    expect(voile.className).toContain("items-end");
    expect(voile.className).toContain("min-[821px]:items-center");
    expect(d.className).toContain("rounded-t-lg");
  });

  it("la bulle provisoire est retirée et la question reste dans le compositeur ; aucun message d'erreur ; un seul appel au serveur", async () => {
    await envoyerAvecPii();
    await tick();
    expect(screen.queryAllByText(QUESTION).filter((e) => e.tagName !== "TEXTAREA")).toHaveLength(0);
    expect(champ().value).toBe(QUESTION);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(envoyerQuestion).toHaveBeenCalledTimes(1); // rien n'est enregistré tant que l'envoi n'est pas confirmé
    expect(envoyerQuestion.mock.calls[0][1]).toEqual({ client_message_id: expect.any(String), contenu: QUESTION });
  });

  it("« Modifier » ferme le dialogue, rend le focus au compositeur, texte conservé, aucun renvoi", async () => {
    const d = await envoyerAvecPii();
    await tick();
    fireEvent.click(within(d).getByRole("button", { name: "Modifier" }));
    await waitFor(() => expect(dialogue()).toBeNull());
    expect(document.activeElement).toBe(champ());
    expect(champ().value).toBe(QUESTION);
    expect(envoyerQuestion).toHaveBeenCalledTimes(1);
    expect(lireEtatEnvoi().confirmationPii).toBeNull();
  });

  it("Échap équivaut à « Modifier » (couche au sommet de la pile)", async () => {
    await envoyerAvecPii();
    await tick();
    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(dialogue()).toBeNull());
    expect(document.activeElement).toBe(champ());
    expect(champ().value).toBe(QUESTION);
    expect(envoyerQuestion).toHaveBeenCalledTimes(1);
  });

  it("focus piégé : Tab depuis « Envoyer quand même » revient à « Modifier »", async () => {
    const d = await envoyerAvecPii();
    const envoyer = within(d).getByRole("button", { name: "Envoyer quand même" });
    envoyer.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toBe(within(d).getByRole("button", { name: "Modifier" }));
  });

  it("« Envoyer quand même » renvoie la MÊME question avec le même identifiant et pii_confirmee ; la bulle réapparaît, le champ est vidé", async () => {
    const d = await envoyerAvecPii();
    await tick();
    const premier = envoyerQuestion.mock.calls[0][1] as { client_message_id: string; contenu: string };
    fireEvent.click(within(d).getByRole("button", { name: "Envoyer quand même" }));
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(2));
    expect(envoyerQuestion.mock.calls[1][1]).toEqual({
      client_message_id: premier.client_message_id,
      contenu: QUESTION,
      pii_confirmee: true,
    });
    await waitFor(() => expect(screen.getAllByText(QUESTION).filter((e) => e.tagName !== "TEXTAREA")).toHaveLength(1)); // bulle
    expect(dialogue()).toBeNull();
    expect(champ().value).toBe("");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: TEXTES_PANNES.arreter })); // génération en cours : Stop
  });

  it("double clic sur « Envoyer quand même » : un seul envoi confirmé", async () => {
    const d = await envoyerAvecPii();
    await tick();
    const bouton = within(d).getByRole("button", { name: "Envoyer quand même" });
    fireEvent.click(bouton);
    fireEvent.click(bouton);
    await tick();
    expect(envoyerQuestion).toHaveBeenCalledTimes(2); // l'envoi initial et UN envoi confirmé
  });

  it("après « Envoyer quand même » le focus va au bouton Stop (génération en cours), jamais à un élément démonté", async () => {
    const d = await envoyerAvecPii();
    await tick();
    fireEvent.click(within(d).getByRole("button", { name: "Envoyer quand même" }));
    await waitFor(() => expect(dialogue()).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: TEXTES_PANNES.arreter })));
  });

  it("« Renvoyer » après une confirmation conserve pii_confirmee (même identifiant, même contenu), sans nouveau dialogue", async () => {
    envoyerQuestion.mockReset();
    envoyerQuestion.mockRejectedValueOnce(new ErreurApi("PII_CONFIRMATION_REQUISE", 422));
    envoyerQuestion.mockRejectedValueOnce(new ErreurApi("FOURNISSEUR_IA_INDISPONIBLE", 503)); // classification en panne après confirmation
    envoyerQuestion.mockImplementation(async () => fluxOuvert());
    render(<VueSession sessionId={A} />);
    await waitFor(() => expect(envoyerBtn().getAttribute("aria-disabled")).toBe("true"));
    saisir(QUESTION);
    await waitFor(() => expect(envoyerBtn().getAttribute("aria-disabled")).toBeNull());
    fireEvent.click(envoyerBtn());
    const d = await screen.findByRole("alertdialog");
    await tick();
    fireEvent.click(within(d).getByRole("button", { name: "Envoyer quand même" }));
    const renvoyer = await screen.findByRole("button", { name: TEXTES_PANNES.renvoyer });
    fireEvent.click(renvoyer);
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(3));
    const [premier, confirme, renvoi] = envoyerQuestion.mock.calls.map((c) => c[1]);
    expect(confirme).toEqual({ ...premier, pii_confirmee: true });
    expect(renvoi).toEqual(confirme); // même client_message_id, même contenu, même drapeau
    expect(dialogue()).toBeNull();
  });

  it("la limite par minute reçue à la confirmation affiche le bandeau de la story 5.3 sans perdre la question", async () => {
    const d = await envoyerAvecPii(() => {
      throw new ErreurApi("RATE_LIMITED", 429, 30);
    });
    await tick();
    fireEvent.click(within(d).getByRole("button", { name: "Envoyer quand même" }));
    await screen.findByTestId("banner-guardrail");
    await waitFor(() => expect(champ().value).toBe(QUESTION));
    expect(dialogue()).toBeNull();
    expect(envoyerBtn().getAttribute("aria-disabled")).toBe("true"); // décompte en cours
  });

  it("une seconde demande de confirmation (même question) rouvre le dialogue sans doublon", async () => {
    const d = await envoyerAvecPii(() => {
      throw new ErreurApi("PII_CONFIRMATION_REQUISE", 422);
    });
    await tick();
    fireEvent.click(within(d).getByRole("button", { name: "Envoyer quand même" }));
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(2));
    await screen.findByRole("alertdialog");
    expect(screen.getAllByRole("alertdialog")).toHaveLength(1);
    expect(champ().value).toBe(QUESTION);
  });
});

describe("depuis l'Accueil", () => {
  it("la Session créée est réutilisée : confirmation puis renvoi dans la même Session, aucune seconde Session", async () => {
    creerSession.mockResolvedValue({ id: A, titre: null, cree_le: "2026-11-14T10:00:00Z" });
    envoyerQuestion.mockRejectedValueOnce(new ErreurApi("PII_CONFIRMATION_REQUISE", 422));
    envoyerQuestion.mockImplementation(async () => fluxOuvert());
    render(<AccueilConnecte />);
    saisir(QUESTION);
    fireEvent.click(envoyerBtn());
    const d = await screen.findByRole("alertdialog");
    await tick();
    expect(champ().value).toBe(QUESTION);
    fireEvent.click(within(d).getByRole("button", { name: "Envoyer quand même" }));
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(2));
    expect(creerSession).toHaveBeenCalledTimes(1);
    expect(envoyerQuestion.mock.calls[1][0]).toBe(A);
    expect(envoyerQuestion.mock.calls[1][1]).toMatchObject({ contenu: QUESTION, pii_confirmee: true });
  });
});

describe("Accueil démonté avec une confirmation en attente", () => {
  afterEach(() => definirDelaiAdoption(5000));

  async function accueilAvecConfirmation() {
    creerSession.mockResolvedValue({ id: A, titre: null, cree_le: "2026-11-14T10:00:00Z" });
    envoyerQuestion.mockRejectedValueOnce(new ErreurApi("PII_CONFIRMATION_REQUISE", 422));
    const accueil = render(<AccueilConnecte />);
    saisir(QUESTION);
    fireEvent.click(envoyerBtn());
    await screen.findByRole("alertdialog");
    await waitFor(() => expect(lireEtatEnvoi().confirmationPii).not.toBeNull());
    return accueil;
  }

  it("aucun dialogue périmé : la confirmation est purgée si la page de Session ne l'adopte pas", async () => {
    definirDelaiAdoption(30);
    const accueil = await accueilAvecConfirmation();
    accueil.unmount();
    expect(lireEtatEnvoi().confirmationPii).not.toBeNull(); // délai laissé à la navigation
    await waitFor(() => expect(lireEtatEnvoi().confirmationPii).toBeNull());
  });

  it("la page de Session qui s'attache dans le délai garde la confirmation", async () => {
    definirDelaiAdoption(60);
    const accueil = await accueilAvecConfirmation();
    accueil.unmount();
    attacherSession(A);
    await tick(120);
    expect(lireEtatEnvoi().confirmationPii).not.toBeNull();
  });
});
