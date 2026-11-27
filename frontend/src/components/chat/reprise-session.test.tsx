import { act, cleanup, configure, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi } from "@/lib/api/client";

const listerMessages = vi.fn();
const listerSessions = vi.fn();
vi.mock("@/lib/sessions/api", () => ({
  listerMessages: (...a: unknown[]) => listerMessages(...a),
  listerSessions: (...a: unknown[]) => listerSessions(...a),
}));

import type { MessageSession } from "@/lib/sessions/api";
import { enregistrerBrouillon, lireBrouillon } from "@/lib/brouillons";
import { actualiserListe, initialiserListe, lireEtatListe, reinitialiserListe, signalerSessionIntrouvable } from "@/lib/sessions/liste";
import { fusionnerDernierePage } from "./use-conversation";
import { VueSession } from "./vue-session";

configure({ asyncUtilTimeout: 15000 }); // rendu Markdown chargé à la demande : le premier rendu peut dépasser 1 s sous charge

const A = "00000000-0000-4000-8000-00000000000a";

function msg(id: number, role: "utilisateur" | "assistant", contenu: string, minute: number, statut = "ok"): MessageSession {
  return {
    id: `00000000-0000-4000-8000-${String(id).padStart(12, "0")}`,
    role,
    contenu,
    statut,
    cree_le: new Date(Date.UTC(2026, 10, 13, 10, minute)).toISOString(),
    sources: [],
  } as unknown as MessageSession;
}
const Q1 = msg(1, "utilisateur", "Première question", 1);
const R1 = msg(2, "assistant", "Première réponse", 2);
const Q2 = msg(3, "utilisateur", "Seconde question", 3);
const R2 = msg(4, "assistant", "Seconde réponse", 4);

const textes = () => within(screen.getByRole("region", { name: "Conversation" })).getAllByRole("article").map((a) => a.textContent);
const PRECEDENTS = "Afficher les messages précédents";

beforeEach(() => {
  listerMessages.mockReset();
  listerSessions.mockReset();
  reinitialiserListe();
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  window.localStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
});

describe("reprise : pages de la conversation", () => {
  it("charge la dernière page puis la page antérieure par curseur, sans doublon, et retire le bouton à la fin", async () => {
    listerMessages.mockResolvedValueOnce({ items: [Q2, R2], next_cursor: "c1" });
    listerMessages.mockResolvedValueOnce({ items: [Q1, R1], next_cursor: null });
    render(<VueSession sessionId={A} />);
    await screen.findByText("Seconde réponse");
    expect(listerMessages.mock.calls[0]).toEqual([A, { signal: expect.any(AbortSignal) }]);
    const bouton = screen.getByRole("button", { name: PRECEDENTS });
    expect(bouton.className).toMatch(/min-h-touch/); // 44 px, au clavier (bouton natif)
    // en haut de la conversation : avant la zone des messages
    expect(bouton.compareDocumentPosition(screen.getByRole("region", { name: "Conversation" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(bouton);
    await waitFor(() => expect(textes()).toEqual(["Première question", "Première réponse", "Seconde question", "Seconde réponse"]));
    expect(listerMessages.mock.calls[1]).toEqual([A, { avant: "c1", signal: expect.any(AbortSignal) }]);
    expect(screen.queryByRole("button", { name: PRECEDENTS })).toBeNull();
  });

  it("garde le bouton tant que next_cursor n'est pas nul et enchaîne les pages", async () => {
    listerMessages.mockResolvedValueOnce({ items: [Q2, R2], next_cursor: "c1" });
    listerMessages.mockResolvedValueOnce({ items: [msg(5, "utilisateur", "Avant", 0)], next_cursor: "c2" });
    render(<VueSession sessionId={A} />);
    await screen.findByText("Seconde réponse");
    fireEvent.click(screen.getByRole("button", { name: PRECEDENTS }));
    await screen.findByText("Avant");
    expect(screen.getByRole("button", { name: PRECEDENTS })).toBeTruthy();
  });

  it("conserve la position de lecture : le premier message visible reste à la même place", async () => {
    listerMessages.mockResolvedValueOnce({ items: [Q2, R2], next_cursor: "c1" });
    listerMessages.mockResolvedValueOnce({ items: [Q1, R1], next_cursor: null });
    // Mise en page simulée : chaque enfant de la zone des messages occupe 100 px, le haut de la page est à 0.
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      const zone = this.parentElement;
      const rang = zone?.tagName === "SECTION" ? Array.from(zone.children).indexOf(this) : 0;
      return { top: rang * 100 - window.scrollY, bottom: 0, left: 0, right: 0, width: 0, height: 100, x: 0, y: 0, toJSON: () => ({}) };
    });
    render(<VueSession sessionId={A} />);
    await screen.findByText("Seconde réponse");
    const premier = within(screen.getByRole("region", { name: "Conversation" })).getAllByRole("article")[0];
    // Les effets de montage des Réponses (suivi vers le bas) s'exécutent parfois après le rendu observé : on les vide avant de compter.
    await act(async () => {});
    vi.mocked(window.scrollTo).mockClear();
    fireEvent.click(screen.getByRole("button", { name: PRECEDENTS }));
    await screen.findByText("Première réponse");
    // Deux messages ajoutés au-dessus : le premier message visible a glissé de 200 px, la page défile d'autant.
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    expect(window.scrollTo).toHaveBeenLastCalledWith(0, 200);
    expect(premier.isConnected).toBe(true); // même nœud : pas de remontage de ce qui était affiché
  });

  it("échec de la page antérieure : « Réessayer », messages déjà chargés conservés, puis succès", async () => {
    listerMessages.mockResolvedValueOnce({ items: [Q2, R2], next_cursor: "c1" });
    listerMessages.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    listerMessages.mockResolvedValueOnce({ items: [Q1, R1], next_cursor: null });
    render(<VueSession sessionId={A} />);
    await screen.findByText("Seconde réponse");
    fireEvent.click(screen.getByRole("button", { name: PRECEDENTS }));
    expect((await screen.findByRole("alert")).textContent).toBe("Les messages précédents n'ont pas pu être chargés.");
    expect(textes()).toEqual(["Seconde question", "Seconde réponse"]);
    fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
    await screen.findByText("Première réponse");
    expect(listerMessages.mock.calls[2][1]).toMatchObject({ avant: "c1" }); // même curseur
    expect(screen.queryByRole("alert")).toBeNull();
    expect(textes()).toHaveLength(4);
  });

  it("une Réponse rechargée garde sources, état d'erreur et « Renvoyer » comme en direct, sans étapes de recherche", async () => {
    const source = { id: "s1", ordre: 1, type: "web", titre: "Cours de réseaux", url: "https://a.example.org/", domaine: "a.example.org", partiel: false, etat: "disponible", image_disponible: false };
    const avecSource = { ...R1, decision: "web", issue: "ok", sources: [source] } as unknown as MessageSession;
    const enErreur = msg(6, "assistant", "Début de réponse", 5, "erreur");
    listerMessages.mockResolvedValue({ items: [Q1, avecSource, msg(7, "utilisateur", "Suite", 4), enErreur], next_cursor: null });
    render(<VueSession sessionId={A} />);
    expect(await screen.findByText("Début de réponse")).toBeTruthy();
    expect(screen.getByText(/Cours de réseaux/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Renvoyer" })).toBeTruthy();
    expect(screen.queryByText(/Recherche dans vos cours/)).toBeNull();
  });
});

describe("reprise : actualisation, note et relecture", () => {
  it("note fixe et « Actualiser » quand la dernière question n'a pas de réponse visible ; elle disparaît avec la réponse", async () => {
    listerMessages.mockResolvedValueOnce({ items: [Q1, R1, Q2], next_cursor: null });
    listerMessages.mockResolvedValueOnce({ items: [Q1, R1, Q2, R2], next_cursor: null });
    render(<VueSession sessionId={A} />);
    expect(await screen.findByText("La réponse n'est pas encore disponible.")).toBeTruthy();
    expect(screen.getAllByRole("status").some((n) => n.textContent?.includes("pas encore disponible"))).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Actualiser" }));
    await screen.findByText("Seconde réponse");
    expect(screen.queryByText("La réponse n'est pas encore disponible.")).toBeNull();
    expect(screen.queryByRole("button", { name: "Actualiser" })).toBeNull();
    expect(textes()).toEqual(["Première question", "Première réponse", "Seconde question", "Seconde réponse"]);
  });

  it("pas de note quand la dernière message est une Réponse", async () => {
    listerMessages.mockResolvedValue({ items: [Q1, R1], next_cursor: null });
    render(<VueSession sessionId={A} />);
    await screen.findByText("Première réponse");
    expect(screen.queryByText("La réponse n'est pas encore disponible.")).toBeNull();
  });

  it("« Actualiser » en échec : note conservée et message d'échec", async () => {
    listerMessages.mockResolvedValueOnce({ items: [Q1], next_cursor: null });
    listerMessages.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    render(<VueSession sessionId={A} />);
    await screen.findByText("La réponse n'est pas encore disponible.");
    fireEvent.click(screen.getByRole("button", { name: "Actualiser" }));
    expect(await screen.findByText("La conversation n'a pas pu être actualisée.")).toBeTruthy();
    expect(screen.getByText("La réponse n'est pas encore disponible.")).toBeTruthy();
  });

  it("l'actualisation relit la dernière page et fusionne avec les pages plus anciennes déjà chargées, sans doublon", async () => {
    listerMessages.mockResolvedValueOnce({ items: [Q2], next_cursor: "c1" });
    listerMessages.mockResolvedValueOnce({ items: [Q1, R1], next_cursor: null });
    listerMessages.mockResolvedValueOnce({ items: [Q2, R2], next_cursor: "c1" });
    render(<VueSession sessionId={A} />);
    await screen.findByText("La réponse n'est pas encore disponible.");
    fireEvent.click(screen.getByRole("button", { name: PRECEDENTS }));
    await screen.findByText("Première réponse");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Actualiser" }));
    });
    await screen.findByText("Seconde réponse");
    expect(textes()).toEqual(["Première question", "Première réponse", "Seconde question", "Seconde réponse"]);
    expect(screen.queryByRole("button", { name: PRECEDENTS })).toBeNull(); // tout l'historique est déjà chargé
  });
});

describe("reprise : fusion pure", () => {
  it("garde les messages plus anciens que la page relue, remplace le reste, sans doublon", () => {
    const f = fusionnerDernierePage([Q1, R1, Q2], "c0", [Q2, R2], "c1");
    expect(f.messages.map((m) => m.id)).toEqual([Q1.id, R1.id, Q2.id, R2.id]);
    expect(f.curseur).toBe("c0");
  });
  it("une page relue qui couvre tout adopte son curseur ; une Réponse disparue est retirée", () => {
    const f = fusionnerDernierePage([Q2, R2], null, [Q1, R1, Q2], "cX");
    expect(f.messages.map((m) => m.id)).toEqual([Q1.id, R1.id, Q2.id]);
    expect(f.curseur).toBe("cX");
    expect(fusionnerDernierePage([Q1], "c", [], null)).toEqual({ messages: [], curseur: null });
  });
});

describe("reprise : session introuvable", () => {
  it("écran « Cette session n'existe plus. » sans message ni titre de session, lien Accueil, brouillon supprimé", async () => {
    enregistrerBrouillon(A, "Un brouillon à oublier");
    expect(lireBrouillon(A)).toBe("Un brouillon à oublier");
    listerMessages.mockRejectedValue(new ErreurApi("SESSION_INTROUVABLE", 404));
    render(<VueSession sessionId={A} />);
    expect(await screen.findByText("Cette session n'existe plus.")).toBeTruthy();
    expect(screen.getByRole("link", { name: /Accueil/ }).getAttribute("href")).toBe("/accueil");
    expect(screen.queryAllByRole("article")).toHaveLength(0);
    expect(screen.queryByRole("textbox")).toBeNull();
    await waitFor(() => expect(lireBrouillon(A)).toBeNull());
    expect(lireEtatListe().introuvables).toContain(A);
  });

  it("identifiant mal formé : même écran, sans appel", async () => {
    render(<VueSession sessionId="abc" />);
    expect(await screen.findByText("Cette session n'existe plus.")).toBeTruthy();
    expect(listerMessages).not.toHaveBeenCalled();
  });

  it("un échec de stockage ne casse pas l'écran (try/catch)", async () => {
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => {
      throw new Error("stockage bloqué");
    });
    listerMessages.mockRejectedValue(new ErreurApi("SESSION_INTROUVABLE", 404));
    render(<VueSession sessionId={A} />);
    expect(await screen.findByText("Cette session n'existe plus.")).toBeTruthy();
  });

  it("la ligne de la liste locale est retirée au prochain rechargement, pas avant", async () => {
    const ligne = (id: string) => ({ id, titre: id, cree_le: "2026-11-13T10:00:00Z", maj_le: "2026-11-13T10:00:00Z" });
    listerSessions.mockResolvedValue({ items: [ligne(A), ligne("autre")], next_cursor: null });
    initialiserListe("prof");
    await waitFor(() => expect(lireEtatListe().statut).toBe("ok"));
    signalerSessionIntrouvable(A);
    expect(lireEtatListe().items.map((s) => s.id)).toEqual([A, "autre"]); // pas encore rechargée
    actualiserListe();
    await waitFor(() => expect(lireEtatListe().items.map((s) => s.id)).toEqual(["autre"]));
  });
});

describe("reprise : brouillon", () => {
  it("le brouillon de la session est restauré à l'ouverture et chaque session a le sien", async () => {
    enregistrerBrouillon(A, "Brouillon de A");
    listerMessages.mockResolvedValue({ items: [Q1, R1], next_cursor: null });
    render(<VueSession sessionId={A} />);
    await screen.findByText("Première réponse");
    await waitFor(() => expect((screen.getByRole("textbox", { name: "Votre question" }) as HTMLTextAreaElement).value).toBe("Brouillon de A"));
  });
});
