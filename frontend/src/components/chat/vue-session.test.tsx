import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi } from "@/lib/api/client";

const listerMessages = vi.fn();
vi.mock("@/lib/sessions/api", () => ({
  listerMessages: (...a: unknown[]) => listerMessages(...a),
}));

import type { MessageSession } from "@/lib/sessions/api";
import PageSession from "@/app/(application)/(student)/session/[session_id]/page";
import { useConversation } from "./use-conversation";
import { VueSession } from "./vue-session";

const A = "00000000-0000-4000-8000-00000000000a";
const B = "00000000-0000-4000-8000-00000000000b";

function msg(id: number, role: "utilisateur" | "assistant", contenu: string, statut = "ok"): MessageSession {
  return { id: `00000000-0000-4000-8000-${String(id).padStart(12, "0")}`, role, contenu, statut, cree_le: "2026-11-13T10:00:00Z" } as MessageSession;
}
const champ = () => screen.getByRole("textbox", { name: "Votre question" }) as HTMLTextAreaElement;
const saisir = (v: string) => fireEvent.change(champ(), { target: { value: v } });

function differe<T>() {
  let resoudre!: (v: T) => void;
  let rejeter!: (e: unknown) => void;
  const promesse = new Promise<T>((ok, ko) => {
    resoudre = ok;
    rejeter = ko;
  });
  return { promesse, resoudre, rejeter };
}

beforeEach(() => {
  listerMessages.mockReset();
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo; // jsdom : défilement non implémenté (3.5b)
  window.localStorage.clear();
});
afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

describe("VueSession : chargement et conversation", () => {
  it("affiche des squelettes neutres pendant le chargement, avec le compositeur", () => {
    listerMessages.mockReturnValue(new Promise(() => {}));
    render(<VueSession sessionId={A} />);
    expect(screen.getByRole("status", { name: "Chargement de la conversation" })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(champ()).toBeTruthy();
    expect(listerMessages.mock.calls[0][0]).toBe(A);
  });

  it("affiche la conversation dans l'ordre reçu : question à droite (85 %), réponse sans bulle", async () => {
    listerMessages.mockResolvedValue({ items: [msg(1, "utilisateur", "Qu'est-ce qu'un routeur ?"), msg(2, "assistant", "Un routeur relie des réseaux.")] });
    render(<VueSession sessionId={A} />);
    const zone = await screen.findByRole("region", { name: "Conversation" });
    expect(screen.queryByRole("status", { name: "Chargement de la conversation" })).toBeNull();
    const articles = within(zone).getAllByRole("article");
    expect(articles.map((a) => a.textContent)).toEqual(["Qu'est-ce qu'un routeur ?", "Un routeur relie des réseaux."]);
    expect(articles[0].getAttribute("aria-label")).toBe("Votre question");
    expect(articles[1].getAttribute("aria-label")).toBe("Réponse de Ragsco");
    expect(articles[0].firstElementChild?.className).toMatch(/max-w-\[85%\]/);
    expect(articles[0].firstElementChild?.className).toMatch(/bg-surface/);
    // Réponse : l'avatar de marque (3.5b) précède le contenu, qui occupe toute la colonne sans bulle.
    expect(articles[1].lastElementChild?.className).not.toMatch(/bg-surface/);
    expect(articles[1].lastElementChild?.className).toMatch(/flex-1/);
    expect(champ()).toBeTruthy();
  });

  it.each(["erreur", "interrompue"])("une Réponse « %s » rechargée affiche son texte conservé", async (statut) => {
    listerMessages.mockResolvedValue({ items: [msg(1, "utilisateur", "Question"), msg(2, "assistant", "Début de la répon", statut)] });
    render(<VueSession sessionId={A} />);
    expect(await screen.findByText("Début de la répon")).toBeTruthy();
    expect(screen.getAllByRole("article")).toHaveLength(2);
  });

  it("le contenu est du texte, jamais du HTML", async () => {
    listerMessages.mockResolvedValue({ items: [msg(1, "assistant", "<img src=x onerror=alert(1)> **gras**")] });
    const { container } = render(<VueSession sessionId={A} />);
    await screen.findByText(/gras/);
    expect(container.querySelector("img")).toBeNull();
  });

  it("une Session sans message affiche seulement le compositeur", async () => {
    listerMessages.mockResolvedValue({ items: [] });
    render(<VueSession sessionId={A} />);
    await waitFor(() => expect(screen.queryByRole("status", { name: "Chargement de la conversation" })).toBeNull());
    expect(screen.queryAllByRole("article")).toHaveLength(0);
    expect(champ()).toBeTruthy();
  });
});

describe("VueSession : erreurs", () => {
  it("échec : message par code et « Réessayer » relance le chargement", async () => {
    listerMessages.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    listerMessages.mockResolvedValueOnce({ items: [msg(1, "utilisateur", "Revenue")] });
    render(<VueSession sessionId={A} />);
    const alerte = await screen.findByRole("alert");
    expect(alerte.textContent).toBe("Le service est momentanément indisponible. Réessayez dans un instant.");
    fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
    expect(screen.getByRole("status", { name: "Chargement de la conversation" })).toBeTruthy();
    expect(await screen.findByText("Revenue")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(listerMessages).toHaveBeenCalledTimes(2);
  });

  it("erreur inconnue : texte de repli", async () => {
    listerMessages.mockRejectedValueOnce(new Error("boom"));
    render(<VueSession sessionId={A} />);
    expect((await screen.findByRole("alert")).textContent).toBe("Quelque chose s'est mal passé. Réessayez dans un instant.");
  });

  it("compositeur désactivé pendant le chargement et l'erreur, actif ensuite", async () => {
    const envoi = () => screen.getByRole("button", { name: /envoyer/i });
    listerMessages.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    listerMessages.mockResolvedValueOnce({ items: [] });
    render(<VueSession sessionId={A} />);
    saisir("Une question");
    expect(envoi().getAttribute("aria-disabled")).toBe("true");
    await screen.findByRole("alert");
    expect(champ().value).toBe("Une question");
    expect(envoi().getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
    await waitFor(() => expect(screen.queryByRole("status", { name: "Chargement de la conversation" })).toBeNull());
    expect(envoi().getAttribute("aria-disabled")).not.toBe("true");
  });

  it("aria-busy pendant le chargement seulement", async () => {
    listerMessages.mockResolvedValue({ items: [] });
    const { container } = render(<VueSession sessionId={A} />);
    expect(container.querySelector("[aria-busy='true']")).toBeTruthy();
    await waitFor(() => expect(container.querySelector("[aria-busy]")).toBeNull());
  });

  it("« Réessayer » : le focus reste sur un élément stable, puis va au titre", async () => {
    const d = differe<{ items: MessageSession[] }>();
    listerMessages.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    listerMessages.mockReturnValueOnce(d.promesse);
    render(<VueSession sessionId={A} />);
    const bouton = await screen.findByRole("button", { name: "Réessayer" });
    bouton.focus();
    fireEvent.click(bouton);
    const region = screen.getByRole("status", { name: "Chargement de la conversation" });
    await waitFor(() => expect(document.activeElement).toBe(region));
    await act(async () => d.resoudre({ items: [msg(1, "utilisateur", "Revenue")] }));
    await screen.findByText("Revenue");
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1, hidden: true }));
  });

  it("CONNEXION_EXPIREE : pas d'écran d'erreur ni de « Réessayer » pendant la redirection", async () => {
    listerMessages.mockRejectedValueOnce(new ErreurApi("CONNEXION_EXPIREE", 401));
    render(<VueSession sessionId={A} />);
    await waitFor(() => expect(listerMessages).toHaveBeenCalled());
    await act(async () => {});
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button", { name: "Réessayer" })).toBeNull();
    expect(screen.getByRole("status", { name: "Chargement de la conversation" })).toBeTruthy();
  });

  it("Réponse retirée : jamais son texte, seulement le bandeau (adapté story 5.8)", async () => {
    listerMessages.mockResolvedValue({ items: [msg(1, "utilisateur", "Q"), msg(2, "assistant", "texte retiré", "retiree")] });
    render(<VueSession sessionId={A} />);
    expect(await screen.findByText("Réponse retirée : elle ne respecte pas les règles de l'assistant.")).toBeTruthy();
    expect(screen.queryByText("texte retiré")).toBeNull();
  });

  it("SESSION_INTROUVABLE : « Cette session n'existe plus. » et lien vers l'Accueil", async () => {
    listerMessages.mockRejectedValueOnce(new ErreurApi("SESSION_INTROUVABLE", 404));
    render(<VueSession sessionId={A} />);
    const alerte = await screen.findByRole("alert");
    expect(alerte.textContent).toBe("Cette session n'existe plus.");
    expect(screen.queryByRole("button", { name: "Réessayer" })).toBeNull();
    const lien = screen.getByRole("link", { name: "Retour à l'Accueil" });
    expect(lien.getAttribute("href")).toBe("/accueil");
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("identifiant mal formé : même écran, sans appel", () => {
    render(<VueSession sessionId="pas-un-uuid" />);
    expect(screen.getByRole("alert").textContent).toBe("Cette session n'existe plus.");
    expect(listerMessages).not.toHaveBeenCalled();
  });
});

describe("VueSession : brouillon et changement de Session", () => {
  it("brouillon propre à la Session, sans fuite de l'une à l'autre", async () => {
    listerMessages.mockResolvedValue({ items: [] });
    const { rerender } = render(<VueSession key={A} sessionId={A} />);
    await waitFor(() => expect(screen.queryByRole("status", { name: "Chargement de la conversation" })).toBeNull());
    saisir("brouillon de A");
    expect(window.localStorage.getItem(`ragsco:brouillon:${A}`)).toBe("brouillon de A");
    expect(window.localStorage.getItem("ragsco:brouillon:accueil")).toBeNull();

    rerender(<VueSession key={B} sessionId={B} />);
    await waitFor(() => expect(listerMessages).toHaveBeenCalledTimes(2));
    expect(champ().value).toBe("");
    saisir("brouillon de B");
    expect(window.localStorage.getItem(`ragsco:brouillon:${B}`)).toBe("brouillon de B");

    rerender(<VueSession key={A} sessionId={A} />);
    await waitFor(() => expect(champ().value).toBe("brouillon de A"));
  });

  it("brouillon d'une Session lu à l'ouverture", async () => {
    window.localStorage.setItem(`ragsco:brouillon:${A}`, "reprise");
    listerMessages.mockResolvedValue({ items: [] });
    render(<VueSession sessionId={A} />);
    await waitFor(() => expect(champ().value).toBe("reprise"));
  });

  it("envoi simulé : le brouillon de la Session est vidé", async () => {
    listerMessages.mockResolvedValue({ items: [] });
    // Adapté en 3.5a : sans `surEnvoyer`, l'envoi est désormais réel ; le simulacre est fourni explicitement.
    render(<VueSession sessionId={A} surEnvoyer={() => undefined} />);
    await waitFor(() => expect(screen.queryByRole("status", { name: "Chargement de la conversation" })).toBeNull());
    saisir("ma question");
    fireEvent.click(screen.getByRole("button", { name: /envoyer/i }));
    await waitFor(() => expect(champ().value).toBe(""));
    expect(window.localStorage.getItem(`ragsco:brouillon:${A}`)).toBeNull();
  });

  it("surEnvoyer est appelé avec la question", async () => {
    listerMessages.mockResolvedValue({ items: [] });
    const surEnvoyer = vi.fn();
    render(<VueSession sessionId={A} surEnvoyer={surEnvoyer} />);
    await waitFor(() => expect(screen.queryByRole("status", { name: "Chargement de la conversation" })).toBeNull());
    saisir("Pourquoi ?");
    fireEvent.click(screen.getByRole("button", { name: /envoyer/i }));
    await waitFor(() => expect(surEnvoyer).toHaveBeenCalledWith("Pourquoi ?"));
  });

  it("changer de Session remet les squelettes et ignore la réponse tardive de l'ancienne", async () => {
    const a = differe<{ items: MessageSession[] }>();
    const b = differe<{ items: MessageSession[] }>();
    listerMessages.mockImplementation((id: string) => (id === A ? a.promesse : b.promesse));
    const { rerender } = render(<VueSession key={A} sessionId={A} />);
    rerender(<VueSession key={B} sessionId={B} />);
    expect(screen.getByRole("status", { name: "Chargement de la conversation" })).toBeTruthy();
    await act(async () => a.resoudre({ items: [msg(1, "utilisateur", "Question de A")] }));
    expect(screen.queryByText("Question de A")).toBeNull();
    expect(screen.getByRole("status", { name: "Chargement de la conversation" })).toBeTruthy();
    await act(async () => b.resoudre({ items: [msg(2, "utilisateur", "Question de B")] }));
    expect(await screen.findByText("Question de B")).toBeTruthy();
    expect(screen.queryByText("Question de A")).toBeNull();
  });

  it("la requête de l'ancienne Session est annulée au changement", async () => {
    listerMessages.mockReturnValue(new Promise(() => {}));
    const { rerender } = render(<VueSession key={A} sessionId={A} />);
    const signalA = listerMessages.mock.calls[0][1].signal as AbortSignal;
    rerender(<VueSession key={B} sessionId={B} />);
    expect(signalA.aborted).toBe(true);
  });
});

describe("useConversation : sans remontage, aucune fuite entre Sessions", () => {
  it("le résultat de A n'est jamais présenté pour B, même avant la fin du chargement de B", async () => {
    const b = differe<{ items: MessageSession[] }>();
    listerMessages.mockImplementation((id: string) =>
      id === A ? Promise.resolve({ items: [msg(1, "utilisateur", "de A")] }) : b.promesse,
    );
    const { result, rerender } = renderHook(({ id }) => useConversation(id), { initialProps: { id: A } });
    await waitFor(() => expect(result.current.etat).toBe("ok"));
    expect(result.current.messages).toHaveLength(1);
    rerender({ id: B });
    expect(result.current.etat).toBe("chargement");
    expect(result.current.messages).toHaveLength(0);
    await act(async () => b.resoudre({ items: [] }));
    expect(result.current.etat).toBe("ok");
    expect(result.current.messages).toHaveLength(0);
  });

  it("une erreur tardive de A est ignorée une fois B affichée", async () => {
    const a = differe<{ items: MessageSession[] }>();
    listerMessages.mockImplementation((id: string) => (id === A ? a.promesse : Promise.resolve({ items: [] })));
    const { result, rerender } = renderHook(({ id }) => useConversation(id), { initialProps: { id: A } });
    rerender({ id: B });
    await waitFor(() => expect(result.current.etat).toBe("ok"));
    await act(async () => a.rejeter(new ErreurApi("SESSION_INTROUVABLE", 404)));
    expect(result.current.etat).toBe("ok");
  });
});

describe("page /session/[session_id]", () => {
  it("lit l'identifiant de l'URL et monte la conversation", async () => {
    listerMessages.mockResolvedValue({ items: [msg(1, "utilisateur", "Bonjour")] });
    render(await PageSession({ params: Promise.resolve({ session_id: A }) }));
    expect(await screen.findByText("Bonjour")).toBeTruthy();
    expect(listerMessages.mock.calls[0][0]).toBe(A);
  });
});
