import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

let chemin = "/accueil";
vi.mock("next/navigation", () => ({ usePathname: () => chemin }));
const listerSessions = vi.fn();
const creerSession = vi.fn();
const envoyerQuestion = vi.fn();
vi.mock("@/lib/sessions/api", () => ({
  listerSessions: (...a: unknown[]) => listerSessions(...a),
  creerSession: (...a: unknown[]) => creerSession(...a),
  envoyerQuestion: (...a: unknown[]) => envoyerQuestion(...a),
}));
vi.mock("@/lib/auth/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/auth/session")>()),
  deconnecter: vi.fn(),
}));

import { ErreurApi } from "@/lib/api/client";
import { envoyerDansSession, envoyerDepuisAccueil, lireEtatEnvoi, reinitialiserEnvoi } from "@/lib/sessions/envoi";
import { reinitialiserListe } from "@/lib/sessions/liste";
import { simulerSysteme } from "@/lib/theme/test-utils";
import { Coquille } from "./coquille";
import { ListeSessions } from "./liste-sessions";

const PROFIL = {
  id: "etu-1",
  email: "awa@example.invalid",
  nom: "Awa Diallo",
  actif: true,
  role: "etudiant" as const,
  mode_affichage: "systeme" as const,
  information_vue: true,
};
const MAINTENANT = new Date(2026, 10, 14, 10, 0, 0);
const loc = (j: number, h = 9) => new Date(2026, 10, j, h, 0, 0).toISOString();
const sess = (id: string, titre: string | null, maj_le: string) => ({ id, titre, cree_le: maj_le, maj_le });

function differee<T>() {
  let resoudre!: (v: T) => void;
  const promesse = new Promise<T>((ok) => {
    resoudre = ok;
  });
  return { promesse, resoudre };
}

function fluxFin() {
  const enc = new TextEncoder();
  const fin = { message_id: "m1", statut: "ok", decision: "cours", issue: "ok", web_non_consulte: false, sujet_sensible: false };
  return new ReadableStream<Uint8Array>({
    start(c) {
      c.enqueue(enc.encode(`event: fin\ndata: ${JSON.stringify(fin)}\n\n`));
      c.close();
    },
  });
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: MAINTENANT });
  simulerSysteme(false);
  reinitialiserListe();
  reinitialiserEnvoi();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  chemin = "/accueil";
  listerSessions.mockReset();
  creerSession.mockReset();
  envoyerQuestion.mockReset();
});

const rendre = () => render(<ListeSessions proprietaire={PROFIL.id} />);

describe("Liste des sessions : contenu", () => {
  it("regroupe sous Aujourd'hui, Hier, 7 derniers jours, Plus ancien", async () => {
    listerSessions.mockResolvedValue({
      items: [
        sess("a", "Question du jour", loc(14, 9)),
        sess("b", "Question d'hier", loc(13, 23)),
        sess("c", "Il y a sept jours", loc(7, 0)),
        sess("d", "Il y a huit jours", loc(6, 23)),
      ],
      next_cursor: null,
    });
    rendre();
    await screen.findByText("Question du jour");
    const titres = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(titres).toEqual(["Aujourd'hui", "Hier", "7 derniers jours", "Plus ancien"]);
    const groupe = (nom: string) => screen.getByRole("heading", { name: nom }).closest("section")!;
    expect(within(groupe("Aujourd'hui")).getByText("Question du jour")).toBeTruthy();
    expect(within(groupe("Hier")).getByText("Question d'hier")).toBeTruthy();
    expect(within(groupe("7 derniers jours")).getByText("Il y a sept jours")).toBeTruthy();
    expect(within(groupe("Plus ancien")).getByText("Il y a huit jours")).toBeTruthy();
  });

  it("un groupe sans session n'est pas affiché", async () => {
    listerSessions.mockResolvedValue({ items: [sess("a", "Seule", loc(14, 9))], next_cursor: null });
    rendre();
    await screen.findByText("Seule");
    expect(screen.queryByRole("heading", { name: "Hier" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Plus ancien" })).toBeNull();
  });

  it("ligne : lien /session/{id} de 44 px, titre tronqué en fin sur une ligne, menu « … » à part (story 4.5)", async () => {
    listerSessions.mockResolvedValue({ items: [sess("s-1", "Un titre", loc(14))], next_cursor: null });
    rendre();
    const lien = (await screen.findByText("Un titre")).closest("a")!;
    expect(lien.getAttribute("href")).toBe("/session/s-1");
    expect(lien.className).toContain("min-h-touch");
    expect(lien.className).toContain("rounded-md");
    expect(lien.querySelector("span")!.className).toContain("truncate");
    expect(screen.getByRole("button", { name: "Actions de la session" }).closest("a")).toBeNull(); // hors du lien
  });

  it("titre échappé : le HTML s'affiche comme texte", async () => {
    const hostile = '<img src=x onerror="alert(1)"><b>gras</b>';
    listerSessions.mockResolvedValue({ items: [sess("s-1", hostile, loc(14))], next_cursor: null });
    const { container } = rendre();
    expect(await screen.findByText(hostile)).toBeTruthy();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("b")).toBeNull();
  });

  it("titre absent : libellé neutre", async () => {
    listerSessions.mockResolvedValue({ items: [sess("s-1", null, loc(14))], next_cursor: null });
    rendre();
    expect(await screen.findByText("Session sans titre")).toBeTruthy();
  });
});

describe("Liste des sessions : ligne active", () => {
  it("la session ouverte porte aria-current, fond accent-soft et barre ; les autres non ; défile dans la vue", async () => {
    const defiler = vi.fn();
    Element.prototype.scrollIntoView = defiler;
    try {
      chemin = "/session/s-2";
      listerSessions.mockResolvedValue({
        items: [sess("s-1", "Première", loc(14, 9)), sess("s-2", "Ouverte", loc(14, 8))],
        next_cursor: null,
      });
      rendre();
      const ouverte = (await screen.findByText("Ouverte")).closest("a")!;
      expect(ouverte.getAttribute("aria-current")).toBe("page");
      expect(ouverte.className).toContain("bg-accent-soft");
      expect(ouverte.className).toContain("before:bg-accent-vis");
      expect(ouverte.className).toContain("before:w-0.5");
      expect(screen.getByText("Première").closest("a")!.hasAttribute("aria-current")).toBe(false);
      expect(defiler).toHaveBeenCalledTimes(1);
      expect(defiler.mock.contexts[0]).toBe(ouverte);
    } finally {
      delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    }
  });

  it("route hors /session/{id} : aucune ligne active", async () => {
    chemin = "/accueil";
    listerSessions.mockResolvedValue({ items: [sess("s-1", "A", loc(14))], next_cursor: null });
    rendre();
    await screen.findByText("A");
    expect(document.querySelector("[aria-current]")).toBeNull();
  });
});

describe("Liste des sessions : chargement, vide, erreur", () => {
  it("squelettes (3 lignes) pendant le chargement sans bloquer Nouvelle session, le profil ni la navigation", async () => {
    const d = differee<unknown>();
    listerSessions.mockReturnValue(d.promesse);
    render(<Coquille profil={PROFIL} />);
    const barre = screen.getByTestId("barre-laterale");
    const etat = within(barre).getByRole("status", { name: "Chargement de vos sessions" });
    expect(etat.children).toHaveLength(3);
    expect(within(barre).getByRole("link", { name: "Nouvelle session" })).toBeTruthy();
    expect(within(barre).getByText("Awa Diallo")).toBeTruthy();
    expect(within(barre).getByRole("navigation", { name: "Navigation principale" })).toBeTruthy();
    await act(async () => d.resoudre({ items: [], next_cursor: null }));
    expect(await within(barre).findByText("Vos sessions apparaîtront ici.")).toBeTruthy();
  });

  it("liste vide : message neutre, ni erreur ni zéro", async () => {
    listerSessions.mockResolvedValue({ items: [], next_cursor: null });
    rendre();
    expect(await screen.findByText("Vos sessions apparaîtront ici.")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByText(/^0$/)).toBeNull();
  });

  it("erreur : message, icône d'avertissement, « Réessayer » recharge ; la barre reste utilisable", async () => {
    listerSessions.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    render(<Coquille profil={PROFIL} />);
    const alerte = await screen.findByRole("alert");
    expect(within(alerte).getByText("Vos sessions n'ont pas pu être chargées.")).toBeTruthy();
    expect(alerte.querySelector("svg")).toBeTruthy();
    expect(alerte.innerHTML).not.toMatch(/danger|red-/);
    expect(screen.getAllByRole("link", { name: "Nouvelle session" }).length).toBeGreaterThan(0);
    listerSessions.mockResolvedValueOnce({ items: [sess("a", "Revenue", loc(14))], next_cursor: null });
    fireEvent.click(within(alerte).getByRole("button", { name: "Réessayer" }));
    expect(await screen.findByText("Revenue")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("403 : le refus est transmis à la garde (écrans 1.5/1.6) ; une autre erreur ne l'est pas", async () => {
    const surAcces = vi.fn();
    listerSessions.mockRejectedValueOnce(new ErreurApi("COMPTE_DESACTIVE", 403));
    render(<ListeSessions proprietaire={PROFIL.id} surAcces={surAcces} />);
    await waitFor(() => expect(surAcces).toHaveBeenCalledTimes(1));
    expect((surAcces.mock.calls[0][0] as ErreurApi).code).toBe("COMPTE_DESACTIVE");
    cleanup();
    reinitialiserListe();
    surAcces.mockClear();
    listerSessions.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    render(<ListeSessions proprietaire={PROFIL.id} surAcces={surAcces} />);
    await screen.findByRole("alert");
    expect(surAcces).not.toHaveBeenCalled();
  });

  it("un autre compte ne voit jamais la liste du précédent", async () => {
    listerSessions.mockResolvedValueOnce({ items: [sess("a", "Privé de A", loc(14))], next_cursor: null });
    const { rerender } = render(<ListeSessions proprietaire="etu-A" />);
    await screen.findByText("Privé de A");
    const d = differee<unknown>();
    listerSessions.mockReturnValueOnce(d.promesse);
    rerender(<ListeSessions proprietaire="etu-B" />);
    expect(screen.queryByText("Privé de A")).toBeNull();
    expect(screen.getByRole("status", { name: "Chargement de vos sessions" })).toBeTruthy();
  });
});

describe("Liste des sessions : Afficher plus de sessions", () => {
  const page1 = { items: [sess("a", "Page 1", loc(14, 9))], next_cursor: "c1" };

  it("charge la page suivante par curseur, l'ajoute à la fin, garde la ligne active, puis disparaît", async () => {
    chemin = "/session/a";
    listerSessions.mockResolvedValueOnce(page1);
    rendre();
    await screen.findByText("Page 1");
    listerSessions.mockResolvedValueOnce({ items: [sess("b", "Page 2", loc(13, 9))], next_cursor: null });
    fireEvent.click(screen.getByRole("button", { name: "Afficher plus de sessions" }));
    await screen.findByText("Page 2");
    expect(listerSessions).toHaveBeenLastCalledWith("c1");
    expect(screen.getAllByTestId("session-row").map((l) => l.textContent)).toEqual(["Page 1", "Page 2"]);
    expect(screen.getByText("Page 1").closest("a")!.getAttribute("aria-current")).toBe("page");
    expect(screen.queryByRole("button", { name: "Afficher plus de sessions" })).toBeNull();
  });

  it("bouton de 44 px, absent sans curseur suivant", async () => {
    listerSessions.mockResolvedValueOnce(page1);
    rendre();
    const bouton = await screen.findByRole("button", { name: "Afficher plus de sessions" });
    expect(bouton.className).toContain("min-h-touch");
    cleanup();
    reinitialiserListe();
    listerSessions.mockResolvedValueOnce({ items: page1.items, next_cursor: null });
    rendre();
    await screen.findByText("Page 1");
    expect(screen.queryByRole("button", { name: "Afficher plus de sessions" })).toBeNull();
  });

  it("échec de la page : la liste reste, « Réessayer » sous le bouton, puis succès", async () => {
    listerSessions.mockResolvedValueOnce(page1);
    rendre();
    await screen.findByText("Page 1");
    listerSessions.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    fireEvent.click(screen.getByRole("button", { name: "Afficher plus de sessions" }));
    const alerte = await screen.findByRole("alert");
    expect(screen.getByText("Page 1")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Afficher plus de sessions" })).toBeTruthy();
    listerSessions.mockResolvedValueOnce({ items: [sess("b", "Page 2", loc(13, 9))], next_cursor: null });
    fireEvent.click(within(alerte).getByRole("button", { name: "Réessayer" }));
    expect(await screen.findByText("Page 2")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("Liste des sessions : mise à jour après l'envoi d'une question", () => {
  it("la nouvelle session apparaît en tête sous Aujourd'hui avec son titre, sans bloquer le flux", async () => {
    listerSessions.mockResolvedValueOnce({ items: [sess("vieille", "Ancienne", loc(10, 9))], next_cursor: null });
    rendre();
    await screen.findByText("Ancienne");
    const relecture = differee<unknown>();
    listerSessions.mockReturnValue(relecture.promesse); // relecture lente : le flux ne l'attend pas
    creerSession.mockResolvedValue({ id: "neuve", titre: null, cree_le: loc(14, 10) });
    envoyerQuestion.mockResolvedValue(fluxFin());
    await act(async () => {
      expect(await envoyerDepuisAccueil("Qu'est-ce qu'un routeur ?", vi.fn())).toEqual({ ok: true });
    });
    await waitFor(() => expect(lireEtatEnvoi().envois[0]?.phase).toBe("termine")); // flux fini, relecture en attente
    expect(screen.queryByText("Qu'est-ce qu'un routeur ?")).toBeNull();
    await act(async () =>
      relecture.resoudre({
        items: [sess("neuve", "Qu'est-ce qu'un routeur ?", loc(14, 10)), sess("vieille", "Ancienne", loc(10, 9))],
        next_cursor: null,
      }),
    );
    const titre = await screen.findByText("Qu'est-ce qu'un routeur ?");
    const aujourdhui = screen.getByRole("heading", { name: "Aujourd'hui" }).closest("section")!;
    expect(within(aujourdhui).getByText("Qu'est-ce qu'un routeur ?")).toBeTruthy();
    expect(screen.getAllByTestId("session-row")[0]).toBe(titre.closest("a"));
  });

  it("une session reprise remonte en tête ; les sessions chargées au-delà de la première page sont conservées", async () => {
    listerSessions.mockResolvedValueOnce({
      items: [sess("a", "A", loc(14, 9)), sess("b", "B", loc(13, 9))],
      next_cursor: "c1",
    });
    rendre();
    await screen.findByText("B");
    listerSessions.mockResolvedValueOnce({ items: [sess("c", "C", loc(5, 9))], next_cursor: null });
    fireEvent.click(screen.getByRole("button", { name: "Afficher plus de sessions" }));
    await screen.findByText("C");
    listerSessions.mockResolvedValue({
      items: [sess("b", "B", loc(14, 10)), sess("a", "A", loc(14, 9))],
      next_cursor: "c-page-1",
    });
    envoyerQuestion.mockResolvedValue(fluxFin());
    await act(async () => {
      envoyerDansSession("b", "Encore une question");
    });
    await waitFor(() => expect(screen.getAllByTestId("session-row").map((l) => l.textContent)).toEqual(["B", "A", "C"]));
    expect(screen.queryByRole("button", { name: "Afficher plus de sessions" })).toBeNull(); // fin de liste conservée
  });

  it("échec de la relecture : la liste actuelle reste, sans erreur affichée", async () => {
    listerSessions.mockResolvedValueOnce({ items: [sess("a", "A", loc(14, 9))], next_cursor: null });
    rendre();
    await screen.findByText("A");
    listerSessions.mockRejectedValue(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    creerSession.mockResolvedValue({ id: "n", titre: null, cree_le: loc(14) });
    envoyerQuestion.mockResolvedValue(fluxFin());
    await act(async () => {
      await envoyerDepuisAccueil("Q", vi.fn());
    });
    await waitFor(() => expect(lireEtatEnvoi().envois[0]?.phase).toBe("termine"));
    expect(screen.getByText("A")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("Liste des sessions : tiroir mobile et clavier", () => {
  it("choisir une session dans le tiroir le ferme et rend le focus au contenu", async () => {
    listerSessions.mockResolvedValue({ items: [sess("s-1", "Choisie", loc(14))], next_cursor: null });
    render(<Coquille profil={PROFIL} />);
    await within(screen.getByTestId("barre-laterale")).findByText("Choisie");
    fireEvent.click(screen.getByRole("button", { name: "Ouvrir le menu" }));
    const tiroir = screen.getByRole("dialog");
    const lien = within(tiroir).getByText("Choisie").closest("a")!;
    expect(lien.getAttribute("href")).toBe("/session/s-1");
    fireEvent.click(lien);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("main"));
  });

  it("la ligne est un lien focalisable (Tab, Entrée)", async () => {
    listerSessions.mockResolvedValue({ items: [sess("s-1", "Clavier", loc(14))], next_cursor: null });
    rendre();
    const lien = (await screen.findByText("Clavier")).closest("a")!;
    lien.focus();
    expect(document.activeElement).toBe(lien);
    expect(lien.tabIndex).toBeGreaterThanOrEqual(0);
  });
});
