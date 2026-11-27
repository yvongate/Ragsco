import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ usePathname: () => "/parametres", useRouter: () => ({ replace: vi.fn() }) }));
const listerSessions = vi.fn();
const supprimerHistoriqueApi = vi.fn();
vi.mock("@/lib/sessions/api", () => ({
  listerSessions: (...a: unknown[]) => listerSessions(...a),
  supprimerHistoriqueApi: (...a: unknown[]) => supprimerHistoriqueApi(...a),
  creerSession: vi.fn(),
  envoyerQuestion: vi.fn(),
}));
vi.mock("@/lib/auth/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/auth/session")>()),
  deconnecter: vi.fn(),
}));

import { ErreurApi } from "@/lib/api/client";
import { memoriserProfil, purgerProfil, type Profil } from "@/lib/auth/session";
import { enregistrerBrouillon, lireBrouillon } from "@/lib/brouillons";
import { reinitialiserCouches } from "@/lib/couches";
import { reinitialiserEnvoi } from "@/lib/sessions/envoi";
import { lireEtatListe, reinitialiserListe } from "@/lib/sessions/liste";
import { lireEtatRecherche, reinitialiserRecherche } from "@/lib/sessions/recherche";
import { reinitialiserSuppressions } from "@/lib/sessions/suppression";
import { simulerSysteme } from "@/lib/theme/test-utils";
import { Coquille } from "./coquille";
import { Parametres } from "./parametres";

const ETUDIANT: Profil = {
  id: "etu-1",
  email: "awa@example.invalid",
  nom: "Awa Diallo",
  actif: true,
  role: "etudiant",
  mode_affichage: "systeme",
  information_vue: true,
};
const ADMIN: Profil = { ...ETUDIANT, id: "adm-1", role: "administrateur" };
const loc = (j: number, h = 9) => new Date(2026, 10, j, h, 0, 0).toISOString();
const sess = (id: string, titre: string | null, maj_le = loc(14)) => ({ id, titre, cree_le: maj_le, maj_le });

function differee<T>() {
  let resoudre!: (v: T) => void;
  const promesse = new Promise<T>((ok) => {
    resoudre = ok;
  });
  return { promesse, resoudre };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"], now: new Date(2026, 10, 14, 10, 0, 0) });
  simulerSysteme(false);
  reinitialiserListe();
  reinitialiserSuppressions();
  reinitialiserCouches();
  memoriserProfil(ETUDIANT);
  listerSessions.mockResolvedValue({ items: [sess("s-1", "Première"), sess("s-2", "Seconde")], next_cursor: null });
});
afterEach(() => {
  cleanup();
  reinitialiserEnvoi();
  reinitialiserRecherche();
  purgerProfil();
  vi.useRealTimers();
  window.localStorage.clear();
  listerSessions.mockReset();
  supprimerHistoriqueApi.mockReset();
});

const rendre = (profil: Profil = ETUDIANT) =>
  render(
    <Coquille profil={profil}>
      <Parametres />
    </Coquille>,
  );
const bouton = () => screen.getByRole("button", { name: "Supprimer tout l'historique" });

async function ouvrir() {
  rendre();
  await within(screen.getByTestId("barre-laterale")).findByText("Première");
  fireEvent.click(bouton());
  return screen.getByRole("alertdialog", { name: "Supprimer tout l'historique ?" });
}

describe("Section « Historique » des Paramètres", () => {
  it("Étudiant : titre, phrase d'explication, bouton de 44 px avec icône trash de danger (jamais en accent), ni nombre ni titre", async () => {
    rendre();
    await within(screen.getByTestId("barre-laterale")).findByText("Première");
    const principal = screen.getByRole("main");
    const section = within(principal).getByRole("heading", { name: "Historique" }).closest("section") as HTMLElement;
    expect(within(section).getByText("Vos sessions et leurs messages seront supprimés définitivement.")).toBeTruthy();
    const b = within(section).getByRole("button", { name: "Supprimer tout l'historique" });
    expect(b.className).toContain("min-h-touch");
    expect(b.className).toContain("text-danger");
    expect(b.className).not.toContain("accent");
    expect(b.querySelector("svg.lucide-trash-2")).toBeTruthy();
    expect(section.textContent).not.toMatch(/\d/); // aucun nombre de sessions
    expect(section.textContent).not.toContain("Première"); // aucun titre de session
  });

  it("absente pour l'Administrateur (mode d'affichage et déconnexion seulement)", () => {
    memoriserProfil(ADMIN);
    rendre(ADMIN);
    expect(screen.queryByRole("heading", { name: "Historique" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Supprimer tout l'historique" })).toBeNull();
  });

  it("le bouton reste disponible quand la liste de la barre latérale est vide", async () => {
    listerSessions.mockResolvedValue({ items: [], next_cursor: null });
    rendre();
    await within(screen.getByTestId("barre-laterale")).findByText("Vos sessions apparaîtront ici.");
    expect(bouton()).toBeTruthy();
  });
});

describe("Dialogue de suppression de tout l'historique", () => {
  it("titre, texte, « Annuler » (focus par défaut) et « Tout supprimer » (danger), feuille du bas sur mobile", async () => {
    const d = await ouvrir();
    expect(within(d).getByText("Toutes vos sessions seront supprimées. Elles ne pourront pas être récupérées.")).toBeTruthy();
    const [annuler, tout] = within(d).getAllByRole("button");
    expect(annuler.textContent).toBe("Annuler");
    expect(tout.textContent).toBe("Tout supprimer");
    expect(tout.className).toContain("bg-danger");
    expect(document.activeElement).toBe(annuler);
    expect((d.parentElement as HTMLElement).className).toContain("items-end");
    expect(d.className).toContain("min-[821px]:rounded-lg");
    expect(supprimerHistoriqueApi).not.toHaveBeenCalled();
  });

  it("Échap, le voile et « Annuler » ferment sans rien supprimer et rendent le focus au bouton de la page", async () => {
    await ouvrir();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(bouton());
    fireEvent.click(bouton());
    fireEvent.click(screen.getByRole("alertdialog").parentElement as HTMLElement);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(bouton());
    fireEvent.click(bouton());
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Annuler" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(bouton());
    expect(supprimerHistoriqueApi).not.toHaveBeenCalled();
    expect(screen.getByTestId("barre-laterale").textContent).toContain("Première");
  });

  it("occupé pendant la requête (aria-busy, double activation sans effet) ; à la réponse : liste vidée avec état vide, recherche effacée, toast, brouillons de session supprimés (Accueil conservé), reste sur la page", async () => {
    enregistrerBrouillon("s-1", "brouillon 1");
    enregistrerBrouillon("s-2", "brouillon 2");
    enregistrerBrouillon(null, "brouillon Accueil");
    const requete = differee<{ supprimees: number }>();
    supprimerHistoriqueApi.mockReturnValue(requete.promesse);
    const d = await ouvrir();
    const tout = within(d).getByRole("button", { name: "Tout supprimer" });
    fireEvent.click(tout);
    fireEvent.click(tout);
    expect(tout.getAttribute("aria-busy")).toBe("true");
    expect(tout.hasAttribute("disabled")).toBe(true);
    expect(supprimerHistoriqueApi).toHaveBeenCalledTimes(1);
    expect(supprimerHistoriqueApi).toHaveBeenCalledWith();
    expect(screen.getByTestId("barre-laterale").textContent).toContain("Première"); // rien avant la réponse
    await act(async () => requete.resoudre({ supprimees: 2 }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    const barre = screen.getByTestId("barre-laterale");
    expect(within(barre).getByText("Vos sessions apparaîtront ici.")).toBeTruthy();
    expect(within(barre).queryByText("Première")).toBeNull();
    expect(lireEtatListe().items).toEqual([]);
    expect(lireEtatRecherche().champ).toBe("");
    expect(screen.getAllByRole("status").map((e) => e.textContent).join(" ")).toContain("Historique supprimé");
    expect(lireBrouillon("s-1")).toBeNull();
    expect(lireBrouillon("s-2")).toBeNull();
    expect(lireBrouillon(null)).toBe("brouillon Accueil");
    expect(screen.getByRole("heading", { name: "Paramètres" })).toBeTruthy(); // reste sur la page
  });

  it("une recherche en cours est effacée", async () => {
    supprimerHistoriqueApi.mockResolvedValue({ supprimees: 2 });
    rendre();
    await within(screen.getByTestId("barre-laterale")).findByText("Première");
    const champ = screen.getAllByRole("searchbox")[0] as HTMLInputElement;
    fireEvent.change(champ, { target: { value: "Prem" } });
    expect(lireEtatRecherche().champ).toBe("Prem");
    fireEvent.click(bouton());
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Tout supprimer" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(lireEtatRecherche().champ).toBe("");
    expect((screen.getAllByRole("searchbox")[0] as HTMLInputElement).value).toBe("");
  });
});

describe("Échec de la suppression de l'historique", () => {
  it.each([
    ["5xx", () => new ErreurApi("ERREUR_INTERNE", 500)],
    ["réseau coupé", () => new ErreurApi("SERVICE_INDISPONIBLE", 0)],
  ])("%s : rien n'est supprimé, le dialogue reste ouvert avec le message et un nouvel essai est possible", async (_nom, erreur) => {
    supprimerHistoriqueApi.mockRejectedValue(erreur());
    enregistrerBrouillon("s-1", "brouillon 1");
    const d = await ouvrir();
    fireEvent.click(within(d).getByRole("button", { name: "Tout supprimer" }));
    const alerte = await screen.findByRole("alert");
    expect(alerte.textContent).toBe("L'historique n'a pas pu être supprimé. Réessayez.");
    expect(alerte.querySelector("svg.lucide-triangle-alert")).toBeTruthy();
    expect(alerte.className).not.toMatch(/danger|red/);
    const tout = within(screen.getByRole("alertdialog")).getByRole("button", { name: "Tout supprimer" });
    expect(tout.hasAttribute("disabled")).toBe(false);
    expect(screen.getByTestId("barre-laterale").textContent).toContain("Première"); // liste inchangée
    expect(lireBrouillon("s-1")).toBe("brouillon 1");
    expect(lireEtatListe().annonce).toBeNull();
    supprimerHistoriqueApi.mockResolvedValue({ supprimees: 2 });
    fireEvent.click(tout);
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(supprimerHistoriqueApi).toHaveBeenCalledTimes(2);
  });

  it("401 CONNEXION_EXPIREE : aucun message dans le dialogue, rien n'est vidé", async () => {
    supprimerHistoriqueApi.mockRejectedValue(new ErreurApi("CONNEXION_EXPIREE", 401));
    const d = await ouvrir();
    fireEvent.click(within(d).getByRole("button", { name: "Tout supprimer" }));
    await waitFor(() =>
      expect(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Tout supprimer" }).hasAttribute("disabled")).toBe(false),
    );
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByTestId("barre-laterale").textContent).toContain("Première");
  });
});
