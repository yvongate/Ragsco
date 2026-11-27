import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

let chemin = "/accueil";
const remplacer = vi.fn();
vi.mock("next/navigation", () => ({ usePathname: () => chemin, useRouter: () => ({ replace: remplacer }) }));
const listerSessions = vi.fn();
const supprimerSessionApi = vi.fn();
vi.mock("@/lib/sessions/api", () => ({
  listerSessions: (...a: unknown[]) => listerSessions(...a),
  supprimerSessionApi: (...a: unknown[]) => supprimerSessionApi(...a),
  creerSession: vi.fn(),
  envoyerQuestion: vi.fn(),
}));
vi.mock("@/lib/auth/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/auth/session")>()),
  deconnecter: vi.fn(),
}));

import { ErreurApi } from "@/lib/api/client";
import { enregistrerBrouillon, lireBrouillon } from "@/lib/brouillons";
import { reinitialiserCouches } from "@/lib/couches";
import { arreterGeneration, reinitialiserEnvoi } from "@/lib/sessions/envoi";
import { lireEtatListe, reinitialiserListe } from "@/lib/sessions/liste";
import { reinitialiserSuppressions } from "@/lib/sessions/suppression";
import { simulerSysteme } from "@/lib/theme/test-utils";
import { Coquille } from "./coquille";
import { ListeSessions } from "./liste-sessions";

const etatTest = vi.hoisted(() => ({ sessionEnvoi: null as string | null }));
vi.mock("@/lib/sessions/envoi", async (importOriginal) => {
  const reel = await importOriginal<typeof import("@/lib/sessions/envoi")>();
  return {
    ...reel,
    arreterGeneration: vi.fn(() => true),
    // `sessionEnvoi` : la session que ce navigateur est en train de générer (simulé).
    lireEtatEnvoi: () => (etatTest.sessionEnvoi === null ? reel.lireEtatEnvoi() : { ...reel.lireEtatEnvoi(), sessionId: etatTest.sessionEnvoi }),
  };
});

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
  reinitialiserSuppressions();
  reinitialiserCouches();
  listerSessions.mockResolvedValue({
    items: [sess("s-1", "Première", loc(14, 9)), sess("s-2", "Seconde", loc(14, 8))],
    next_cursor: null,
  });
});
afterEach(() => {
  cleanup();
  reinitialiserEnvoi();
  vi.useRealTimers();
  chemin = "/accueil";
  window.localStorage.clear();
  listerSessions.mockReset();
  supprimerSessionApi.mockReset();
  remplacer.mockReset();
  vi.mocked(arreterGeneration).mockClear();
  etatTest.sessionEnvoi = null;
});

const rendre = () => render(<ListeSessions proprietaire={PROFIL.id} />);
const ligne = (titre: string) => screen.getByText(titre).closest('[data-testid="ligne-session"]') as HTMLElement;
const boutonActions = (titre: string) => within(ligne(titre)).getByRole("button", { name: "Actions de la session" });

async function ouvrirDialogue(titre = "Première") {
  rendre();
  await screen.findByText(titre);
  fireEvent.click(boutonActions(titre));
  fireEvent.click(screen.getByRole("menuitem", { name: "Supprimer" }));
  return screen.getByRole("alertdialog", { name: "Supprimer cette session ?" });
}

describe("Menu « … » : élément « Supprimer »", () => {
  it("après « Renommer », icône trash, teinte de danger sur l'icône et le texte seulement", async () => {
    rendre();
    await screen.findByText("Première");
    fireEvent.click(boutonActions("Première"));
    const [renommer, supprimer] = within(screen.getByRole("menu")).getAllByRole("menuitem");
    expect(renommer.textContent).toBe("Renommer");
    expect(supprimer.textContent).toBe("Supprimer");
    expect(supprimer.className).toContain("text-danger");
    expect(supprimer.className).not.toContain("bg-danger");
    expect(supprimer.querySelector("svg.lucide-trash-2")?.getAttribute("class")).toContain("text-danger");
    expect(renommer.className).not.toContain("text-danger");
  });

  it("aucune suppression sans confirmation : l'élément n'appelle pas l'API", async () => {
    await ouvrirDialogue();
    expect(supprimerSessionApi).not.toHaveBeenCalled();
  });
});

describe("Dialogue de confirmation", () => {
  it("titre, texte, « Annuler » (focus par défaut) puis « Supprimer » (danger), feuille du bas sur mobile et centré sur ordinateur", async () => {
    const d = await ouvrirDialogue();
    expect(within(d).getByText("Elle ne pourra pas être récupérée.")).toBeTruthy();
    const [annuler, supprimer] = within(d).getAllByRole("button");
    expect(annuler.textContent).toBe("Annuler");
    expect(supprimer.textContent).toBe("Supprimer");
    expect(supprimer.className).toContain("bg-danger");
    expect(document.activeElement).toBe(annuler);
    const voile = d.parentElement as HTMLElement;
    expect(voile.className).toContain("items-end");
    expect(voile.className).toContain("min-[821px]:items-center");
    expect(d.className).toContain("rounded-t-lg");
    expect(d.className).toContain("min-[821px]:rounded-lg");
  });

  it("Échap ferme sans rien supprimer et rend le focus au bouton « … »", async () => {
    const d = await ouvrirDialogue();
    expect(d).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(boutonActions("Première"));
    expect(supprimerSessionApi).not.toHaveBeenCalled();
    expect(screen.getByText("Première")).toBeTruthy();
  });

  it("« Annuler » et le voile ferment sans rien supprimer, focus rendu au bouton « … »", async () => {
    const d = await ouvrirDialogue();
    fireEvent.click(within(d).getByRole("button", { name: "Annuler" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(boutonActions("Première"));
    fireEvent.click(boutonActions("Première"));
    fireEvent.click(screen.getByRole("menuitem", { name: "Supprimer" }));
    fireEvent.click(screen.getByRole("alertdialog").parentElement as HTMLElement);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(boutonActions("Première"));
    expect(supprimerSessionApi).not.toHaveBeenCalled();
  });
});

describe("Suppression", () => {
  it("pendant la requête « Supprimer » est occupé (double clic sans effet) ; puis le dialogue se ferme, la ligne disparaît, toast « Session supprimée »", async () => {
    chemin = "/session/s-2"; // une autre session est ouverte : pas de navigation
    const requete = differee<void>();
    supprimerSessionApi.mockReturnValue(requete.promesse);
    render(<Coquille profil={PROFIL} />);
    const barre = screen.getByTestId("barre-laterale");
    await within(barre).findByText("Première");
    fireEvent.click(within(ligne("Première")).getByRole("button", { name: "Actions de la session" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Supprimer" }));
    const d = screen.getByRole("alertdialog");
    const supprimer = within(d).getByRole("button", { name: "Supprimer" });
    fireEvent.click(supprimer);
    fireEvent.click(supprimer);
    expect(supprimer.getAttribute("aria-busy")).toBe("true");
    expect(supprimer.hasAttribute("disabled")).toBe(true);
    expect(supprimerSessionApi).toHaveBeenCalledTimes(1);
    expect(supprimerSessionApi).toHaveBeenCalledWith("s-1");
    expect(screen.getByText("Première")).toBeTruthy(); // la ligne reste tant que le serveur n'a pas répondu
    await act(async () => requete.resoudre());
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(within(barre).queryByText("Première")).toBeNull();
    expect(within(barre).getByText("Seconde")).toBeTruthy();
    expect(screen.getByRole("status").textContent).toContain("Session supprimée");
    expect(remplacer).not.toHaveBeenCalled();
  });

  it("session ouverte supprimée : navigation vers /accueil (remplacement), brouillon vidé, tiroir fermé", async () => {
    chemin = "/session/s-1";
    enregistrerBrouillon("s-1", "Un brouillon");
    enregistrerBrouillon("s-2", "Un autre");
    supprimerSessionApi.mockResolvedValue(undefined);
    const surChoisir = vi.fn();
    const { rerender } = rendre();
    await screen.findByText("Première");
    rerender(<ListeSessions proprietaire={PROFIL.id} onChoisir={surChoisir} />);
    fireEvent.click(boutonActions("Première"));
    fireEvent.click(screen.getByRole("menuitem", { name: "Supprimer" }));
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Supprimer" }));
    await waitFor(() => expect(remplacer).toHaveBeenCalledWith("/accueil"));
    expect(surChoisir).toHaveBeenCalledTimes(1);
    expect(lireBrouillon("s-1")).toBeNull();
    expect(lireBrouillon("s-2")).toBe("Un autre");
    await waitFor(() => expect(screen.queryByText("Première")).toBeNull());
  });

  it("session en cours de génération dans ce navigateur : le flux est interrompu AVANT le DELETE, sans panne affichée", async () => {
    const ordre: string[] = [];
    vi.mocked(arreterGeneration).mockImplementation(() => {
      ordre.push("arret");
      return true;
    });
    supprimerSessionApi.mockImplementation(async () => {
      ordre.push("delete");
    });
    etatTest.sessionEnvoi = "s-1";
    const d = await ouvrirDialogue();
    fireEvent.click(within(d).getByRole("button", { name: "Supprimer" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(ordre).toEqual(["arret", "delete"]);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("session sans génération en cours ici : aucun arrêt demandé", async () => {
    supprimerSessionApi.mockResolvedValue(undefined);
    etatTest.sessionEnvoi = "s-2";
    const d = await ouvrirDialogue();
    fireEvent.click(within(d).getByRole("button", { name: "Supprimer" }));
    await waitFor(() => expect(supprimerSessionApi).toHaveBeenCalled());
    expect(arreterGeneration).not.toHaveBeenCalled();
  });

  it("404 SESSION_INTROUVABLE est un succès : la ligne disparaît, toast « Session supprimée »", async () => {
    supprimerSessionApi.mockRejectedValue(new ErreurApi("SESSION_INTROUVABLE", 404));
    const d = await ouvrirDialogue();
    fireEvent.click(within(d).getByRole("button", { name: "Supprimer" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(screen.queryByText("Première")).toBeNull();
    expect(lireEtatListe().annonce?.message).toBe("Session supprimée");
  });
});

describe("Échec de la suppression", () => {
  it.each([
    ["5xx", () => new ErreurApi("ERREUR_INTERNE", 500)],
    ["réseau coupé", () => new ErreurApi("SERVICE_INDISPONIBLE", 0)],
    ["erreur inattendue", () => new Error("boum")],
  ])("%s : la session reste, le dialogue reste ouvert avec le message et « Supprimer » redevient actif", async (_nom, erreur) => {
    supprimerSessionApi.mockRejectedValue(erreur());
    const d = await ouvrirDialogue();
    fireEvent.click(within(d).getByRole("button", { name: "Supprimer" }));
    const alerte = await screen.findByRole("alert");
    expect(alerte.textContent).toBe("La session n'a pas pu être supprimée. Réessayez.");
    expect(alerte.querySelector("svg.lucide-triangle-alert")).toBeTruthy(); // icône d'avertissement
    expect(alerte.className).not.toMatch(/danger|red/); // sans rouge
    expect(screen.getByText("Première")).toBeTruthy();
    const supprimer = within(screen.getByRole("alertdialog")).getByRole("button", { name: "Supprimer" });
    expect(supprimer.hasAttribute("disabled")).toBe(false);
    expect(supprimer.getAttribute("aria-busy")).toBeNull();
    expect(lireEtatListe().annonce).toBeNull();
    // Nouvel essai.
    supprimerSessionApi.mockResolvedValue(undefined);
    fireEvent.click(supprimer);
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(screen.queryByText("Première")).toBeNull();
    expect(supprimerSessionApi).toHaveBeenCalledTimes(2);
  });

  it("401 CONNEXION_EXPIREE : aucun message dans le dialogue (l'écran de la story 1.6 prend le relais), liste conservée", async () => {
    supprimerSessionApi.mockRejectedValue(new ErreurApi("CONNEXION_EXPIREE", 401));
    const d = await ouvrirDialogue();
    fireEvent.click(within(d).getByRole("button", { name: "Supprimer" }));
    await waitFor(() => expect(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Supprimer" }).hasAttribute("disabled")).toBe(false));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText("Première")).toBeTruthy();
  });
});
