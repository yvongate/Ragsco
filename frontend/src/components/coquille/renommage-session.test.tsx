import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

let chemin = "/accueil";
vi.mock("next/navigation", () => ({ usePathname: () => chemin }));
const listerSessions = vi.fn();
const renommerSessionApi = vi.fn();
vi.mock("@/lib/sessions/api", () => ({
  listerSessions: (...a: unknown[]) => listerSessions(...a),
  renommerSessionApi: (...a: unknown[]) => renommerSessionApi(...a),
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
import { renommerSession, reinitialiserRenommages } from "@/lib/sessions/renommage";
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

function differee<T>() {
  let resoudre!: (v: T) => void;
  let rejeter!: (e: unknown) => void;
  const promesse = new Promise<T>((ok, ko) => {
    resoudre = ok;
    rejeter = ko;
  });
  return { promesse, resoudre, rejeter };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 10, 14, 10, 0, 0) });
  simulerSysteme(false);
  reinitialiserListe();
  reinitialiserRenommages();
  reinitialiserCouches();
  listerSessions.mockResolvedValue({
    items: [sess("s-1", "Ancien titre", loc(14, 9)), sess("s-2", "Autre", loc(14, 8))],
    next_cursor: null,
  });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  chemin = "/accueil";
  listerSessions.mockReset();
  renommerSessionApi.mockReset();
});

const rendre = () => render(<ListeSessions proprietaire={PROFIL.id} />);
const ligne = (titre: string) => screen.getByText(titre).closest('[data-testid="ligne-session"]') as HTMLElement;
const boutonActions = (titre: string) => within(ligne(titre)).getByRole("button", { name: "Actions de la session" });

async function commencer(titre = "Ancien titre") {
  rendre();
  await screen.findByText(titre);
  fireEvent.click(boutonActions(titre));
  fireEvent.click(screen.getByRole("menuitem", { name: "Renommer" }));
  return screen.getByRole("textbox", { name: "Titre de la session" }) as HTMLInputElement;
}

describe("Menu « … » de la ligne", () => {
  it("bouton de 44 px, masqué au repos seulement avec un pointeur précis, visible au tactile", async () => {
    rendre();
    await screen.findByText("Ancien titre");
    const bouton = boutonActions("Ancien titre");
    expect(bouton.className).toContain("size-touch");
    expect(bouton.getAttribute("aria-haspopup")).toBe("menu");
    expect(bouton.getAttribute("aria-expanded")).toBe("false");
    const classes = bouton.className.split(" ");
    const media = "[@media(hover:hover)_and_(pointer:fine)]";
    expect(classes).toContain(`${media}:opacity-0`);
    expect(classes).toContain(`${media}:group-hover:opacity-100`);
    expect(classes).toContain(`${media}:group-focus-within:opacity-100`);
    // Aucune règle de masquage hors de la condition de pointeur : visible partout ailleurs.
    expect(classes.filter((c) => c.includes("opacity-0") && !c.startsWith(media))).toEqual([]);
  });

  it("éléments « Renommer » puis « Supprimer » (story 4.7) ; Échap ferme le menu et rend le focus au bouton", async () => {
    rendre();
    await screen.findByText("Ancien titre");
    const bouton = boutonActions("Ancien titre");
    fireEvent.click(bouton);
    const menu = screen.getByRole("menu", { name: "Actions de la session" });
    expect(within(menu).getAllByRole("menuitem").map((e) => e.textContent)).toEqual(["Renommer", "Supprimer"]);
    expect(document.activeElement).toBe(within(menu).getAllByRole("menuitem")[0]);
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(bouton);
  });

  it("s'ouvre au clavier (flèche bas) et un clic ailleurs le ferme", async () => {
    rendre();
    await screen.findByText("Ancien titre");
    const bouton = boutonActions("Ancien titre");
    bouton.focus();
    fireEvent.keyDown(bouton, { key: "ArrowDown" });
    expect(screen.getByRole("menu")).toBeTruthy();
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("Échap ferme d'abord le menu : le champ de renommage n'existe pas encore", async () => {
    rendre();
    await screen.findByText("Ancien titre");
    fireEvent.click(boutonActions("Ancien titre"));
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(screen.queryByRole("textbox", { name: "Titre de la session" })).toBeNull();
    expect(screen.getByText("Ancien titre")).toBeTruthy();
  });
});

describe("Renommage en ligne : champ", () => {
  it("champ inséré dans la ligne : texte sélectionné, focus, maxlength 80, bordure accent, 16 px, même hauteur de ligne", async () => {
    rendre();
    await screen.findByText("Ancien titre");
    const avant = ligne("Ancien titre").querySelector("a")!.className;
    fireEvent.click(boutonActions("Ancien titre"));
    fireEvent.click(screen.getByRole("menuitem", { name: "Renommer" }));
    const champ = screen.getByRole("textbox", { name: "Titre de la session" }) as HTMLInputElement;
    expect(champ.value).toBe("Ancien titre");
    expect(document.activeElement).toBe(champ);
    expect([champ.selectionStart, champ.selectionEnd]).toEqual([0, "Ancien titre".length]);
    expect(champ.maxLength).toBe(80);
    expect(champ.className).toContain("border-accent-vis");
    expect(champ.className).toContain("body");
    // La ligne garde sa cible de 44 px : le conteneur du champ porte la même hauteur minimale que le lien.
    expect(avant).toContain("min-h-touch");
    expect(champ.parentElement!.className).toContain("min-h-touch");
  });

  it("Entrée : le titre s'affiche aussitôt (optimiste), la requête part avec le titre normalisé", async () => {
    const d = differee<ReturnType<typeof sess>>();
    renommerSessionApi.mockReturnValue(d.promesse);
    const champ = await commencer();
    fireEvent.change(champ, { target: { value: "  Nouveau   titre  " } });
    fireEvent.keyDown(champ, { key: "Enter" });
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.getByText("Nouveau titre")).toBeTruthy(); // avant la réponse
    await waitFor(() => expect(renommerSessionApi).toHaveBeenCalledWith("s-1", "Nouveau titre"));
    await act(async () => d.resoudre(sess("s-1", "Nouveau titre")));
    expect(screen.getByText("Nouveau titre")).toBeTruthy();
    // Focus rendu au bouton « … » de la ligne.
    await waitFor(() => expect(document.activeElement).toBe(boutonActions("Nouveau titre")));
  });

  it("Échap annule : titre précédent, aucune requête, focus sur le bouton", async () => {
    const champ = await commencer();
    fireEvent.change(champ, { target: { value: "Brouillon" } });
    fireEvent.keyDown(champ, { key: "Escape" });
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.getByText("Ancien titre")).toBeTruthy();
    expect(renommerSessionApi).not.toHaveBeenCalled();
    await waitFor(() => expect(document.activeElement).toBe(boutonActions("Ancien titre")));
  });

  it("perte de focus : valide si valide et modifié, annule sinon", async () => {
    renommerSessionApi.mockResolvedValue(sess("s-1", "Par blur"));
    let champ = await commencer();
    fireEvent.change(champ, { target: { value: "Par blur" } });
    fireEvent.blur(champ);
    await waitFor(() => expect(renommerSessionApi).toHaveBeenCalledWith("s-1", "Par blur"));
    expect(screen.queryByRole("textbox")).toBeNull();

    renommerSessionApi.mockClear();
    cleanup();
    reinitialiserListe();
    champ = await commencer(); // titre inchangé
    fireEvent.blur(champ);
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(renommerSessionApi).not.toHaveBeenCalled();

    cleanup();
    reinitialiserListe();
    champ = await commencer(); // titre vidé : annulation, titre précédent
    fireEvent.change(champ, { target: { value: "   " } });
    fireEvent.blur(champ);
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.getByText("Ancien titre")).toBeTruthy();
    expect(renommerSessionApi).not.toHaveBeenCalled();
  });

  it("titre vide ou d'espaces refusé : message associé au champ, icône, sans rouge, le champ reste ouvert", async () => {
    const champ = await commencer();
    fireEvent.change(champ, { target: { value: "   " } });
    fireEvent.keyDown(champ, { key: "Enter" });
    const message = screen.getByText("Le titre ne peut pas être vide.");
    const alerte = message.closest('[role="alert"]')!;
    expect(champ.getAttribute("aria-describedby")).toBe(alerte.id);
    expect(champ.getAttribute("aria-invalid")).toBe("true");
    expect(alerte.querySelector("svg")).toBeTruthy();
    expect(alerte.innerHTML).not.toMatch(/danger|red-/);
    expect(screen.getByRole("textbox", { name: "Titre de la session" })).toBe(champ);
    expect(renommerSessionApi).not.toHaveBeenCalled();
    fireEvent.change(champ, { target: { value: "Corrigé" } });
    expect(screen.queryByText("Le titre ne peut pas être vide.")).toBeNull();
  });

  it("titre inchangé validé par Entrée : fermeture sans requête", async () => {
    const champ = await commencer();
    fireEvent.keyDown(champ, { key: "Enter" });
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(renommerSessionApi).not.toHaveBeenCalled();
  });
});

describe("Renommage en ligne : échecs et annonces", () => {
  it.each([
    ["5xx", new ErreurApi("SERVICE_INDISPONIBLE", 503)],
    ["réseau", new TypeError("fetch failed")],
    ["422", new ErreurApi("REQUETE_INVALIDE", 422)],
  ])("échec %s : titre précédent restauré, champ rouvert avec la saisie, message avec icône, nouvel essai possible", async (_nom, erreur) => {
    renommerSessionApi.mockRejectedValueOnce(erreur);
    const champ = await commencer();
    fireEvent.change(champ, { target: { value: "Ma saisie" } });
    fireEvent.keyDown(champ, { key: "Enter" });
    const rouvert = (await screen.findByRole("textbox", { name: "Titre de la session" })) as HTMLInputElement;
    expect(rouvert.value).toBe("Ma saisie");
    const alerte = screen.getByText("Le titre n'a pas pu être enregistré.").closest('[role="alert"]')!;
    expect(alerte.querySelector("svg")).toBeTruthy();
    expect(alerte.innerHTML).not.toMatch(/danger|red-/);
    expect(rouvert.getAttribute("aria-describedby")).toBe(alerte.id);
    expect(document.activeElement).toBe(rouvert);
    renommerSessionApi.mockResolvedValueOnce(sess("s-1", "Ma saisie"));
    fireEvent.keyDown(rouvert, { key: "Enter" });
    await waitFor(() => expect(renommerSessionApi).toHaveBeenCalledTimes(2));
    expect(screen.getByText("Ma saisie")).toBeTruthy();
  });

  it("après un échec, Échap ferme le champ : le titre précédent est affiché", async () => {
    renommerSessionApi.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    const champ = await commencer();
    fireEvent.change(champ, { target: { value: "Ma saisie" } });
    fireEvent.keyDown(champ, { key: "Enter" });
    const rouvert = await screen.findByRole("textbox", { name: "Titre de la session" });
    fireEvent.keyDown(rouvert, { key: "Escape" });
    expect(screen.getByText("Ancien titre")).toBeTruthy();
  });

  it("toast « Session renommée » (role status) et titre de l'en-tête mobile mis à jour pour la session active", async () => {
    chemin = "/session/s-1";
    renommerSessionApi.mockResolvedValue(sess("s-1", "Titre de l'entête"));
    render(<Coquille profil={PROFIL} />);
    const barre = screen.getByTestId("barre-laterale");
    await within(barre).findByText("Ancien titre");
    expect(within(screen.getByTestId("entete-mobile")).getByText("Ancien titre")).toBeTruthy();
    fireEvent.click(within(barre).getAllByRole("button", { name: "Actions de la session" })[0]);
    fireEvent.click(screen.getByRole("menuitem", { name: "Renommer" }));
    const champ = screen.getByRole("textbox", { name: "Titre de la session" });
    fireEvent.change(champ, { target: { value: "Titre de l'entête" } });
    fireEvent.keyDown(champ, { key: "Enter" });
    await waitFor(() =>
      expect(screen.getAllByRole("status").some((e) => e.textContent === "Session renommée")).toBe(true),
    );
    expect(within(screen.getByTestId("entete-mobile")).getByText("Titre de l'entête")).toBeTruthy();
    // La ligne garde sa place dans le groupe (même ordre).
    const titres = within(barre).getAllByTestId("session-row").map((l) => l.textContent);
    expect(titres).toEqual(["Titre de l'entête", "Autre"]);
  });

  it("404 SESSION_INTROUVABLE : la ligne est retirée et le toast « Cette session n'existe plus. » apparaît", async () => {
    renommerSessionApi.mockRejectedValue(new ErreurApi("SESSION_INTROUVABLE", 404));
    render(<Coquille profil={PROFIL} />);
    const barre = screen.getByTestId("barre-laterale");
    await within(barre).findByText("Ancien titre");
    fireEvent.click(within(barre).getAllByRole("button", { name: "Actions de la session" })[0]);
    fireEvent.click(screen.getByRole("menuitem", { name: "Renommer" }));
    const champ = screen.getByRole("textbox", { name: "Titre de la session" });
    fireEvent.change(champ, { target: { value: "Perdu" } });
    fireEvent.keyDown(champ, { key: "Enter" });
    await waitFor(() => expect(within(barre).queryByText("Perdu")).toBeNull());
    expect(within(barre).queryByText("Ancien titre")).toBeNull();
    expect(within(barre).getByText("Autre")).toBeTruthy();
    expect(screen.getByText("Cette session n'existe plus.")).toBeTruthy();
  });
});

describe("Renommage : file d'envoi et échappement", () => {
  it("deux renommages rapides : seule la dernière valeur est envoyée", async () => {
    renommerSessionApi.mockImplementation(async (_id: string, titre: string) => sess("s-1", titre));
    rendre();
    await screen.findByText("Ancien titre");
    const premier = renommerSession("s-1", "Premier");
    const second = renommerSession("s-1", "Second");
    expect(await premier).toEqual({ ok: false, raison: "remplace" });
    expect(await second).toEqual({ ok: true });
    expect(renommerSessionApi).toHaveBeenCalledTimes(1);
    expect(renommerSessionApi).toHaveBeenCalledWith("s-1", "Second");
    expect(screen.getByText("Second")).toBeTruthy();
  });

  it("un renommage envoyé puis un suivant : envoi dans l'ordre, la réponse périmée ne change rien, le dernier l'emporte", async () => {
    const d1 = differee<ReturnType<typeof sess>>();
    renommerSessionApi.mockReturnValueOnce(d1.promesse);
    renommerSessionApi.mockImplementationOnce(async (_i: string, titre: string) => sess("s-1", titre));
    rendre();
    await screen.findByText("Ancien titre");
    const a = renommerSession("s-1", "A");
    await waitFor(() => expect(renommerSessionApi).toHaveBeenCalledTimes(1));
    const b = renommerSession("s-1", "B");
    expect(renommerSessionApi).toHaveBeenCalledTimes(1); // B attend la fin de A
    await act(async () => d1.resoudre(sess("s-1", "A")));
    expect(await a).toEqual({ ok: false, raison: "remplace" });
    expect(await b).toEqual({ ok: true });
    expect(renommerSessionApi.mock.calls.map((c) => c[1])).toEqual(["A", "B"]);
    expect(screen.getByText("B")).toBeTruthy();
    expect(screen.queryByText("A")).toBeNull();
  });

  it("un titre HTML ou Markdown est affiché en texte brut, jamais interprété", async () => {
    const hostile = '<img src=x onerror="alert(1)">**gras**';
    renommerSessionApi.mockResolvedValue(sess("s-1", hostile));
    const { container } = render(<ListeSessions proprietaire={PROFIL.id} />);
    await screen.findByText("Ancien titre");
    const champ = await (async () => {
      fireEvent.click(boutonActions("Ancien titre"));
      fireEvent.click(screen.getByRole("menuitem", { name: "Renommer" }));
      return screen.getByRole("textbox", { name: "Titre de la session" });
    })();
    fireEvent.change(champ, { target: { value: hostile } });
    fireEvent.keyDown(champ, { key: "Enter" });
    expect(await screen.findByText(hostile)).toBeTruthy();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("strong")).toBeNull();
  });

  it("titre automatique long ou multiligne : une seule ligne tronquée", async () => {
    listerSessions.mockResolvedValue({ items: [sess("s-9", "Première ligne\nseconde ligne de la question")], next_cursor: null });
    rendre();
    const span = (await screen.findByText(/Première ligne/)) as HTMLElement;
    expect(span.className).toContain("truncate");
  });
});

describe("Renommage : échec puis perte de focus, titres invisibles et en-tête échappé", () => {
  it("après un échec, le blur sans modification annule et ne relance pas le PATCH", async () => {
    renommerSessionApi.mockRejectedValue(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    const champ = await commencer();
    fireEvent.change(champ, { target: { value: "Ma saisie" } });
    fireEvent.keyDown(champ, { key: "Enter" });
    const rouvert = await screen.findByRole("textbox", { name: "Titre de la session" });
    expect(renommerSessionApi).toHaveBeenCalledTimes(1);
    fireEvent.blur(rouvert);
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(screen.getByText("Ancien titre")).toBeTruthy();
    await act(async () => void (await Promise.resolve()));
    expect(renommerSessionApi).toHaveBeenCalledTimes(1); // pas de boucle d'échecs
  });

  it("un titre sans caractère visible est affiché « Session sans titre » (ligne et en-tête mobile)", async () => {
    chemin = "/session/s-1";
    listerSessions.mockResolvedValue({ items: [sess("s-1", "​ㅤ⠀ ‮")], next_cursor: null });
    render(<Coquille profil={PROFIL} />);
    const barre = screen.getByTestId("barre-laterale");
    expect(await within(barre).findByText("Session sans titre")).toBeTruthy();
    expect(within(screen.getByTestId("entete-mobile")).getByText("Ragsco")).toBeTruthy();
  });

  it("titre HTML de la session active : en-tête mobile en texte brut", async () => {
    chemin = "/session/s-1";
    const hostile = '<img src=x onerror="alert(1)"><b>gras</b>';
    listerSessions.mockResolvedValue({ items: [sess("s-1", hostile)], next_cursor: null });
    render(<Coquille profil={PROFIL} />);
    const entete = screen.getByTestId("entete-mobile");
    await waitFor(() => expect(entete.textContent).toContain(hostile));
    expect(entete.querySelector("img")).toBeNull();
    expect(entete.querySelector("b")).toBeNull();
  });
});
