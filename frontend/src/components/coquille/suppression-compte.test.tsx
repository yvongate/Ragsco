import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const appelerApi = vi.fn();
const purgerSessionLocale = vi.fn();
const aller = vi.fn();
vi.mock("@/lib/auth/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/auth/session")>()),
  appelerApi: (...args: unknown[]) => appelerApi(...args),
  purgerSessionLocale: () => purgerSessionLocale(),
  deconnecter: vi.fn(),
}));
vi.mock("@/lib/auth/navigation", () => ({ aller: (u: string) => aller(u) }));

import { ErreurApi } from "@/lib/api/client";
import { consommerMessageConnexion } from "@/lib/auth/message-connexion";
import { memoriserProfil, purgerProfil, type Profil } from "@/lib/auth/session";
import { reinitialiserSuppressionCompte } from "@/lib/auth/suppression-compte";
import { enregistrerBrouillon, lireBrouillon } from "@/lib/brouillons";
import { reinitialiserCouches } from "@/lib/couches";
import { TEXTES_PARAMETRES } from "@/lib/messages";
import { reinitialiserEnregistrement } from "@/lib/theme/enregistrement";
import { reinitialiserMode } from "@/lib/theme/mode";
import { simulerSysteme } from "@/lib/theme/test-utils";
import { Parametres } from "./parametres";

const ETUDIANT: Profil = {
  id: "00000000-0000-0000-0000-000000000001",
  email: "a@example.invalid",
  nom: null,
  actif: true,
  role: "etudiant",
  mode_affichage: "systeme",
  information_vue: true,
};
const ADMIN: Profil = { ...ETUDIANT, id: "00000000-0000-0000-0000-000000000002", role: "administrateur" };
const TEXTE_DIALOGUE =
  "Votre compte, vos sessions et vos évaluations seront supprimés définitivement. Cette action est irréversible. Les sauvegardes sont renouvelées sous 30 jours.";

beforeEach(() => {
  simulerSysteme(false);
  reinitialiserEnregistrement();
  reinitialiserCouches();
  reinitialiserSuppressionCompte();
  purgerSessionLocale.mockResolvedValue(undefined);
  memoriserProfil(ETUDIANT);
});
afterEach(() => {
  cleanup();
  purgerProfil();
  reinitialiserMode();
  reinitialiserEnregistrement();
  window.localStorage.clear();
  window.sessionStorage.clear();
  vi.clearAllMocks();
  appelerApi.mockReset();
});

const declencheur = () => screen.getByRole("button", { name: "Supprimer mon compte" });
function ouvrir() {
  render(<Parametres />);
  fireEvent.click(declencheur());
  return screen.getByRole("alertdialog", { name: "Supprimer mon compte ?" });
}
const action = (dialogue: HTMLElement) => within(dialogue).getByRole("button", { name: "Supprimer mon compte" }) as HTMLButtonElement;
const champ = (dialogue: HTMLElement) => within(dialogue).getByLabelText("Pour confirmer, saisissez le mot SUPPRIMER.");
const saisir = (dialogue: HTMLElement, valeur: string) => fireEvent.change(champ(dialogue), { target: { value: valeur } });

describe("Section « Compte » des Paramètres (story 8.1)", () => {
  it("Étudiant : titre, phrase d'explication et bouton destructif distinct de la section Historique", () => {
    render(<Parametres />);
    const section = screen.getByRole("heading", { name: "Compte" }).closest("section")!;
    expect(within(section).getByText(TEXTES_PARAMETRES.compteAide)).toBeTruthy();
    expect(declencheur().className).toContain("text-danger");
    expect(declencheur().closest("section")).not.toBe(screen.getByRole("button", { name: "Supprimer tout l'historique" }).closest("section"));
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it("Administrateur : la section n'est pas affichée", () => {
    memoriserProfil(ADMIN);
    render(<Parametres />);
    expect(screen.queryByRole("heading", { name: "Compte" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Supprimer mon compte" })).toBeNull();
  });

  it("dialogue : texte exact, focus sur Annuler, bouton inactif tant que SUPPRIMER n'est pas saisi", () => {
    const dialogue = ouvrir();
    expect(within(dialogue).getByText(TEXTE_DIALOGUE)).toBeTruthy();
    expect(dialogue.getAttribute("aria-modal")).toBe("true");
    expect(document.activeElement).toBe(within(dialogue).getByRole("button", { name: "Annuler" }));
    expect(action(dialogue).disabled).toBe(true);
    for (const faux of ["", "supprimer", "SUPPRIME", "Supprimer", "SUPPRIMER mon compte"]) {
      saisir(dialogue, faux);
      expect(action(dialogue).disabled).toBe(true);
    }
    fireEvent.click(action(dialogue));
    expect(appelerApi).not.toHaveBeenCalled();
    saisir(dialogue, "SUPPRIMER");
    expect(action(dialogue).disabled).toBe(false);
  });

  it("clavier : Échap ferme sans rien supprimer et rend le focus au bouton ; Tab reste piégé dans le dialogue", () => {
    const dialogue = ouvrir();
    saisir(dialogue, "SUPPRIMER");
    within(dialogue).getByRole("button", { name: "Annuler" }).focus();
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(dialogue.contains(document.activeElement)).toBe(true);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(declencheur());
    expect(appelerApi).not.toHaveBeenCalled();
  });

  it("Entrée dans le champ confirme seulement quand le mot est exact", async () => {
    appelerApi.mockResolvedValue(undefined);
    const dialogue = ouvrir();
    fireEvent.keyDown(champ(dialogue), { key: "Enter" });
    expect(appelerApi).not.toHaveBeenCalled();
    saisir(dialogue, "SUPPRIMER");
    fireEvent.keyDown(champ(dialogue), { key: "Enter" });
    await waitFor(() => expect(appelerApi).toHaveBeenCalledTimes(1));
  });

  it("succès : un seul DELETE /api/v1/me malgré un double clic, données locales effacées, retour à la connexion avec le message", async () => {
    enregistrerBrouillon("s-1", "brouillon de session");
    enregistrerBrouillon(null, "brouillon d'accueil");
    window.localStorage.setItem("autre", "valeur");
    let terminer!: () => void;
    appelerApi.mockImplementation(() => new Promise<void>((ok) => (terminer = ok)));
    const dialogue = ouvrir();
    saisir(dialogue, "SUPPRIMER");
    fireEvent.click(action(dialogue));
    fireEvent.click(action(dialogue));
    expect(appelerApi).toHaveBeenCalledTimes(1);
    expect(appelerApi).toHaveBeenCalledWith("/api/v1/me", expect.objectContaining({ method: "DELETE", sansRejeu: true }));
    expect(appelerApi.mock.calls[0][1]).not.toHaveProperty("body");
    expect(action(dialogue).disabled).toBe(true); // occupé
    await act(async () => terminer());
    await waitFor(() => expect(aller).toHaveBeenCalledWith("/"));
    expect(purgerSessionLocale).toHaveBeenCalledTimes(1);
    expect(lireBrouillon("s-1")).toBeNull();
    expect(lireBrouillon(null)).toBeNull(); // tout est effacé, y compris l'Accueil
    expect(window.localStorage.getItem("autre")).toBeNull();
    expect(consommerMessageConnexion()).toBe("COMPTE_SUPPRIME");
  });

  it("503 de l'étape d'authentification suivi d'un nouvel essai réussi : même résultat qu'un succès", async () => {
    appelerApi.mockRejectedValueOnce(new ErreurApi("AUTH_INDISPONIBLE", 503)).mockResolvedValueOnce(undefined);
    const dialogue = ouvrir();
    saisir(dialogue, "SUPPRIMER");
    fireEvent.click(action(dialogue));
    await waitFor(() => expect(aller).toHaveBeenCalledWith("/"));
    expect(appelerApi).toHaveBeenCalledTimes(2);
  });

  it("échec : reste dans le dialogue avec le message, sans rouge, sans perte d'accès, et peut réessayer", async () => {
    appelerApi.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    const dialogue = ouvrir();
    saisir(dialogue, "SUPPRIMER");
    fireEvent.click(action(dialogue));
    const alerte = await within(dialogue).findByRole("alert");
    expect(alerte.textContent).toContain("Le compte n'a pas pu être supprimé. Réessayez.");
    expect(alerte.innerHTML).not.toContain("text-danger");
    expect(aller).not.toHaveBeenCalled();
    expect(purgerSessionLocale).not.toHaveBeenCalled();
    expect(window.sessionStorage.length).toBe(0);
    expect(action(dialogue).disabled).toBe(false);
    appelerApi.mockResolvedValueOnce(undefined);
    fireEvent.click(action(dialogue));
    await waitFor(() => expect(aller).toHaveBeenCalledWith("/"));
  });

  it("échec persistant de l'étape d'authentification (503 puis 503) : message d'échec, aucune déconnexion", async () => {
    appelerApi.mockRejectedValue(new ErreurApi("AUTH_INDISPONIBLE", 503));
    const dialogue = ouvrir();
    saisir(dialogue, "SUPPRIMER");
    fireEvent.click(action(dialogue));
    await within(dialogue).findByText("Le compte n'a pas pu être supprimé. Réessayez.");
    expect(appelerApi).toHaveBeenCalledTimes(2);
    expect(aller).not.toHaveBeenCalled();
  });

  it("ADMIN_NON_SUPPRIMABLE : message dédié indexé par code", async () => {
    appelerApi.mockRejectedValueOnce(new ErreurApi("ADMIN_NON_SUPPRIMABLE", 409));
    const dialogue = ouvrir();
    saisir(dialogue, "SUPPRIMER");
    fireEvent.click(action(dialogue));
    await within(dialogue).findByText("Le compte administrateur ne peut pas être supprimé.");
    expect(aller).not.toHaveBeenCalled();
  });

  it("connexion expirée : aucun message dans le dialogue (l'écran dédié prend le relais)", async () => {
    appelerApi.mockRejectedValueOnce(new ErreurApi("CONNEXION_EXPIREE", 401));
    const dialogue = ouvrir();
    saisir(dialogue, "SUPPRIMER");
    fireEvent.click(action(dialogue));
    await waitFor(() => expect(appelerApi).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(action(dialogue).disabled).toBe(false));
    expect(within(dialogue).queryByRole("alert")).toBeNull();
  });
});
