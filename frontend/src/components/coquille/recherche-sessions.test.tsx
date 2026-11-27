import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

let chemin = "/accueil";
vi.mock("next/navigation", () => ({ usePathname: () => chemin }));
const listerSessions = vi.fn();
vi.mock("@/lib/sessions/api", () => ({
  listerSessions: (...a: unknown[]) => listerSessions(...a),
  renommerSessionApi: vi.fn(),
  creerSession: vi.fn(),
  envoyerQuestion: vi.fn(),
}));
vi.mock("@/lib/auth/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/auth/session")>()),
  deconnecter: vi.fn(),
}));

import { ErreurApi } from "@/lib/api/client";
import { reinitialiserCouches } from "@/lib/couches";
import { reinitialiserListe } from "@/lib/sessions/liste";
import { reinitialiserRecherche } from "@/lib/sessions/recherche";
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
const loc = (j: number, h = 9) => new Date(2026, 10, j, h, 0, 0).toISOString();
const sess = (id: string, titre: string | null, maj_le = loc(14)) => ({ id, titre, cree_le: maj_le, maj_le });
const COMPLETE = { items: [sess("a", "Liste complète", loc(14, 9))], next_cursor: null };

function differee<T>() {
  let resoudre!: (v: T) => void;
  const promesse = new Promise<T>((ok) => {
    resoudre = ok;
  });
  return { promesse, resoudre };
}

beforeEach(() => {
  vi.useFakeTimers({ now: new Date(2026, 10, 14, 10, 0, 0) });
  simulerSysteme(false, true);
  reinitialiserListe();
  reinitialiserRecherche();
  reinitialiserCouches();
  listerSessions.mockImplementation(async (_c: unknown, options?: { q?: string }) => (options?.q ? { items: [], next_cursor: null } : COMPLETE));
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  chemin = "/accueil";
  listerSessions.mockReset();
});

const attendre = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
const champ = () => screen.getByRole("searchbox", { name: "Rechercher une session" }) as HTMLInputElement;
const taper = (texte: string) => fireEvent.change(champ(), { target: { value: texte } });
const appelsRecherche = () => listerSessions.mock.calls.filter((c) => (c[1] as { q?: string } | undefined)?.q);

async function rendre() {
  const vue = render(<ListeSessions proprietaire={PROFIL.id} />);
  await attendre(0);
  return vue;
}

describe("Recherche : champ et délai", () => {
  it("région search, champ de 44 px avec libellé, 16 px, aide des raccourcis liée par aria-describedby", async () => {
    await rendre();
    const zone = screen.getByRole("search");
    expect(within(zone).getByRole("searchbox", { name: "Rechercher une session" })).toBe(champ());
    expect(champ().className).toContain("h-touch");
    expect(champ().className).toContain("body");
    const aide = document.getElementById(champ().getAttribute("aria-describedby")!)!;
    expect(aide.textContent).toContain("Ctrl ou Cmd+K");
    expect(aide.textContent).toContain("Maj+O");
  });

  it("la requête part 300 ms après la dernière frappe, une seule fois, avec le texte sans espaces de bord", async () => {
    await rendre();
    listerSessions.mockClear();
    taper("r");
    await attendre(200);
    taper("ré");
    await attendre(200);
    taper("  réseau ");
    await attendre(299);
    expect(appelsRecherche()).toHaveLength(0);
    await attendre(1);
    expect(appelsRecherche()).toHaveLength(1);
    expect(appelsRecherche()[0][0]).toBeNull();
    expect((appelsRecherche()[0][1] as { q: string }).q).toBe("réseau");
  });

  it("espaces seuls : aucune requête, liste complète conservée", async () => {
    await rendre();
    listerSessions.mockClear();
    taper("    ");
    await attendre(500);
    expect(listerSessions).not.toHaveBeenCalled();
    expect(screen.getByText("Liste complète")).toBeTruthy();
  });
});

describe("Recherche : résultats, états et annonces", () => {
  it("squelettes pendant la recherche, puis résultats groupés par date avec la ligne active ; annonce du nombre une fois", async () => {
    chemin = "/session/r2";
    const d = differee<unknown>();
    listerSessions.mockImplementation((_c: unknown, o?: { q?: string }) => (o?.q ? d.promesse : Promise.resolve(COMPLETE)));
    await rendre();
    taper("réseau");
    await attendre(300);
    expect(screen.getByRole("status", { name: "Recherche en cours" })).toBeTruthy();
    expect(screen.queryByText("Liste complète")).toBeNull();
    await act(async () =>
      d.resoudre({ items: [sess("r1", "Résultat un", loc(14, 9)), sess("r2", "Résultat deux", loc(13, 9)), sess("r3", "Résultat trois", loc(1, 9))], next_cursor: null }),
    );
    const titres = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(titres).toEqual(["Aujourd'hui", "Hier", "Plus ancien"]);
    expect(screen.getByText("Résultat deux").closest("a")!.getAttribute("aria-current")).toBe("page");
    expect(screen.getByText("Résultat un").closest("a")!.getAttribute("aria-current")).toBeNull();
    const annonce = screen.getByTestId("annonce-recherche");
    expect(annonce.getAttribute("aria-live")).toBe("polite");
    expect(annonce.textContent).toBe("3 sessions trouvées");
  });

  it.each([
    [1, null, "1 session trouvée"],
    [2, "suite", "Plus de 2 sessions trouvées"],
  ])("annonce pour %i résultat(s)", async (n, suivant, attendu) => {
    listerSessions.mockImplementation(async (_c: unknown, o?: { q?: string }) =>
      o?.q ? { items: Array.from({ length: n }, (_v, i) => sess(`r${i}`, `R${i}`)), next_cursor: suivant } : COMPLETE,
    );
    await rendre();
    taper("x");
    await attendre(300);
    expect(screen.getByTestId("annonce-recherche").textContent).toBe(attendu);
  });

  it("réponse périmée ignorée : la requête précédente est annulée et son résultat tardif n'est pas affiché", async () => {
    const d1 = differee<unknown>();
    const signaux: AbortSignal[] = [];
    listerSessions.mockImplementation((_c: unknown, o?: { q?: string; signal?: AbortSignal }) => {
      if (!o?.q) return Promise.resolve(COMPLETE);
      if (o.signal) signaux.push(o.signal);
      return o.q === "ancien" ? d1.promesse : Promise.resolve({ items: [sess("n", "Résultat récent")], next_cursor: null });
    });
    await rendre();
    taper("ancien");
    await attendre(300);
    taper("récent");
    await attendre(300);
    expect(signaux).toHaveLength(2);
    expect(signaux[0].aborted).toBe(true);
    expect(screen.getByText("Résultat récent")).toBeTruthy();
    await act(async () => d1.resoudre({ items: [sess("o", "Résultat périmé")], next_cursor: null }));
    expect(screen.queryByText("Résultat périmé")).toBeNull();
    expect(screen.getByText("Résultat récent")).toBeTruthy();
    expect(screen.getByTestId("annonce-recherche").textContent).toBe("1 session trouvée");
  });

  it("aucun résultat : « Aucune session trouvée. » et « Effacer la recherche », jamais l'état vide de la liste", async () => {
    await rendre();
    taper("zzz");
    await attendre(300);
    expect(screen.getAllByText("Aucune session trouvée.").length).toBeGreaterThan(0); // texte visible + annonce vocale
    expect(screen.queryByText("Vos sessions apparaîtront ici.")).toBeNull();
    const liens = screen.getAllByRole("button", { name: "Effacer la recherche" });
    fireEvent.click(liens[liens.length - 1]); // le lien du message (le bouton « × » du champ est le premier)
    expect(screen.getByText("Liste complète")).toBeTruthy();
    expect(champ().value).toBe("");
    expect(screen.queryAllByText("Aucune session trouvée.")).toHaveLength(0);
  });

  it("aucune session et aucune recherche : « Vos sessions apparaîtront ici. » ; pendant la saisie, pas d'état vide", async () => {
    listerSessions.mockImplementation(async (_c: unknown, o?: { q?: string }) => ({ items: [], next_cursor: null, q: o?.q }));
    await rendre();
    expect(screen.getByText("Vos sessions apparaîtront ici.")).toBeTruthy();
    taper("abc");
    expect(screen.queryByText("Vos sessions apparaîtront ici.")).toBeNull();
    await attendre(300);
    expect(screen.getAllByText("Aucune session trouvée.").length).toBeGreaterThan(0); // texte visible + annonce vocale
  });

  it("bouton « Effacer la recherche » du champ : la liste revient, le focus reste dans le champ", async () => {
    listerSessions.mockImplementation(async (_c: unknown, o?: { q?: string }) => (o?.q ? { items: [sess("r", "Résultat")], next_cursor: null } : COMPLETE));
    await rendre();
    taper("rés");
    await attendre(300);
    expect(screen.getByText("Résultat")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Effacer la recherche" }));
    expect(screen.getByText("Liste complète")).toBeTruthy();
    expect(document.activeElement).toBe(champ());
  });

  it("champ vidé à la main : liste restaurée sans requête", async () => {
    await rendre();
    taper("a");
    await attendre(300);
    listerSessions.mockClear();
    taper("");
    expect(screen.getByText("Liste complète")).toBeTruthy();
    await attendre(500);
    expect(listerSessions).not.toHaveBeenCalled();
  });

  it("Échap vide la recherche et le focus reste dans le champ ; dans un champ vide, Échap n'est pas consommé", async () => {
    await rendre();
    champ().focus();
    taper("abc");
    await attendre(300);
    const echap = fireEvent.keyDown(champ(), { key: "Escape" });
    expect(echap).toBe(false); // preventDefault : consommé
    expect(champ().value).toBe("");
    expect(document.activeElement).toBe(champ());
    expect(screen.getByText("Liste complète")).toBeTruthy();
    expect(fireEvent.keyDown(champ(), { key: "Escape" })).toBe(true);
  });

  it("erreur : message avec icône, « Réessayer », la liste précédente reste affichée", async () => {
    listerSessions.mockImplementation(async (_c: unknown, o?: { q?: string }) => {
      if (o?.q) throw new ErreurApi("SERVICE_INDISPONIBLE", 503);
      return COMPLETE;
    });
    await rendre();
    taper("abc");
    await attendre(300);
    const alerte = screen.getByRole("alert");
    expect(within(alerte).getByText("La recherche n'a pas pu aboutir.")).toBeTruthy();
    expect(alerte.querySelector("svg")).toBeTruthy();
    expect(alerte.innerHTML).not.toMatch(/danger|red-/);
    expect(screen.getByText("Liste complète")).toBeTruthy();
    listerSessions.mockImplementation(async () => ({ items: [sess("r", "Après réessai")], next_cursor: null }));
    await act(async () => void fireEvent.click(within(alerte).getByRole("button", { name: "Réessayer" })));
    expect(screen.getByText("Après réessai")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("« Afficher plus de sessions » avec la recherche : page suivante du même texte, sans doublon", async () => {
    listerSessions.mockImplementation(async (curseur: string | null, o?: { q?: string }) => {
      if (!o?.q) return COMPLETE;
      return curseur
        ? { items: [sess("r1", "Premier"), sess("r2", "Second")], next_cursor: null }
        : { items: [sess("r1", "Premier")], next_cursor: "c1" };
    });
    await rendre();
    taper("mot");
    await attendre(300);
    await act(async () => void fireEvent.click(screen.getByRole("button", { name: "Afficher plus de sessions" })));
    expect(listerSessions).toHaveBeenLastCalledWith("c1", expect.objectContaining({ q: "mot" }));
    expect(screen.getAllByText("Premier")).toHaveLength(1);
    expect(screen.getByText("Second")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Afficher plus de sessions" })).toBeNull();
    // L'annonce du nombre n'est pas répétée à chaque page.
    expect(screen.getByTestId("annonce-recherche").textContent).toBe("Plus de 1 sessions trouvées");
  });

  it("titres de résultats échappés (HTML et Markdown en texte brut)", async () => {
    const hostile = '<img src=x onerror="alert(1)">**gras**';
    listerSessions.mockImplementation(async (_c: unknown, o?: { q?: string }) => (o?.q ? { items: [sess("h", hostile)], next_cursor: null } : COMPLETE));
    const { container } = await rendre();
    taper("x");
    await attendre(300);
    expect(screen.getByText(hostile)).toBeTruthy();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("strong")).toBeNull();
  });
});

describe("Raccourcis clavier", () => {
  const clavier = (cible: Element | Document, init: KeyboardEventInit) =>
    fireEvent.keyDown(cible, { bubbles: true, cancelable: true, ...init });
  const liens: string[] = [];
  const capter = (e: Event) => {
    e.preventDefault();
    liens.push((e.target as HTMLElement).closest("a")?.getAttribute("href") ?? "");
  };
  beforeEach(() => {
    liens.length = 0;
    document.addEventListener("click", capter, true);
  });
  afterEach(() => document.removeEventListener("click", capter, true));

  async function coquille() {
    render(<Coquille profil={PROFIL} />);
    await attendre(0);
  }

  it("Ctrl+K et Cmd+K placent le focus dans le champ (preventDefault) ; Ctrl+Maj+K n'est pas pris", async () => {
    await coquille();
    expect(clavier(document.body, { key: "k", ctrlKey: true })).toBe(false);
    expect(document.activeElement).toBe(champ());
    (document.activeElement as HTMLElement).blur();
    expect(clavier(document.body, { key: "K", metaKey: true })).toBe(false);
    expect(document.activeElement).toBe(champ());
    (document.activeElement as HTMLElement).blur();
    expect(clavier(document.body, { key: "k", ctrlKey: true, shiftKey: true })).toBe(true);
    expect(document.activeElement).not.toBe(champ());
  });

  it("sur mobile, Ctrl+K ouvre le tiroir et place le focus dans son champ", async () => {
    simulerSysteme(false, false);
    await coquille();
    expect(screen.queryByRole("dialog")).toBeNull();
    clavier(document.body, { key: "k", ctrlKey: true });
    await attendre(0);
    const tiroir = screen.getByRole("dialog");
    expect(document.activeElement).toBe(within(tiroir).getByRole("searchbox", { name: "Rechercher une session" }));
  });

  it("Ctrl+Maj+O ouvre l'Accueil hors saisie, jamais dans le compositeur ni un champ ni un dialogue", async () => {
    await coquille();
    expect(clavier(document.body, { key: "O", ctrlKey: true, shiftKey: true })).toBe(false);
    expect(liens).toEqual(["/accueil"]);
    liens.length = 0;
    const zone = document.createElement("textarea");
    document.body.append(zone);
    expect(clavier(zone, { key: "O", ctrlKey: true, shiftKey: true })).toBe(true);
    expect(clavier(champ(), { key: "O", metaKey: true, shiftKey: true })).toBe(true);
    const dialogue = document.createElement("div");
    dialogue.setAttribute("role", "dialog");
    const interne = document.createElement("button");
    dialogue.append(interne);
    document.body.append(dialogue);
    expect(clavier(interne, { key: "O", ctrlKey: true, shiftKey: true })).toBe(true);
    expect(clavier(interne, { key: "k", ctrlKey: true })).toBe(true);
    expect(liens).toEqual([]);
    zone.remove();
    dialogue.remove();
  });

  it("ni Ctrl+Alt+K ni les touches sans Ctrl/Cmd ne déclenchent quoi que ce soit", async () => {
    await coquille();
    expect(clavier(document.body, { key: "k" })).toBe(true);
    expect(clavier(document.body, { key: "k", ctrlKey: true, altKey: true })).toBe(true);
    expect(document.activeElement).not.toBe(champ());
  });
});

describe("Recherche : saisie limitée, refus 422 et composition IME", () => {
  it("le champ limite la saisie à 100 caractères", async () => {
    await rendre();
    expect(champ().maxLength).toBe(100);
  });

  it("422 : message dédié sans « Réessayer », la liste reste affichée", async () => {
    listerSessions.mockImplementation(async (_c: unknown, o?: { q?: string }) => {
      if (o?.q) throw new ErreurApi("REQUETE_INVALIDE", 422);
      return COMPLETE;
    });
    await rendre();
    taper("abc");
    await attendre(300);
    const alerte = screen.getByRole("alert");
    expect(within(alerte).getByText("Cette recherche n'est pas valide.")).toBeTruthy();
    expect(within(alerte).queryByRole("button", { name: "Réessayer" })).toBeNull();
    expect(screen.queryByText("La recherche n'a pas pu aboutir.")).toBeNull();
    expect(screen.getByText("Liste complète")).toBeTruthy();
  });

  it("composition IME en cours : aucune requête avant compositionend, puis une requête après 300 ms", async () => {
    await rendre();
    listerSessions.mockClear();
    fireEvent.compositionStart(champ());
    fireEvent.input(champ(), { target: { value: "ね" }, isComposing: true });
    await attendre(1000);
    expect(champ().value).toBe("ね");
    expect(appelsRecherche()).toHaveLength(0);
    fireEvent.compositionEnd(champ());
    await attendre(299);
    expect(appelsRecherche()).toHaveLength(0);
    await attendre(1);
    expect(appelsRecherche()).toHaveLength(1);
    expect((appelsRecherche()[0][1] as { q: string }).q).toBe("ね");
  });
});
