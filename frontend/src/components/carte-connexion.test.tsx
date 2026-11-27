import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const replace = vi.fn();
const signInWithOAuth = vi.fn();
const getSession = vi.fn();
const requete = vi.fn();
const signOut = vi.fn();
const aller = vi.fn();

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));
vi.mock("@/lib/auth/supabase", () => ({
  clientSupabase: () => ({ auth: { signInWithOAuth, getSession, signOut } }),
}));
vi.mock("@/lib/auth/navigation", () => ({ aller: (u: string) => aller(u) }));
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  requete: (...args: unknown[]) => requete(...args),
}));

import { ErreurApi } from "@/lib/api/client";
import { poserMessageConnexion } from "@/lib/auth/message-connexion";
import { lireRetour } from "@/lib/auth/retour";
import { MESSAGES_ERREURS } from "@/lib/messages";
import { CarteConnexion } from "./carte-connexion";

beforeEach(() => {
  getSession.mockResolvedValue({ data: { session: null } });
  signInWithOAuth.mockResolvedValue({ error: null });
  signOut.mockResolvedValue({ error: null });
  window.history.pushState({}, "", "/");
});
afterEach(() => {
  cleanup();
  window.sessionStorage.clear();
  vi.clearAllMocks();
});

describe("CarteConnexion", () => {
  it("affiche la carte unique : une phrase et un seul bouton, sans champ", async () => {
    render(<CarteConnexion />);
    expect(screen.getByText("Connectez-vous avec votre compte GitHub.")).toBeTruthy();
    const bouton = screen.getByRole("button", { name: "Continuer avec GitHub" });
    expect(bouton.className).toContain("min-h-12");
    expect(bouton.querySelector("svg")).toBeTruthy();
    expect(screen.getAllByRole("button")).toHaveLength(1);
    expect(document.querySelectorAll("input")).toHaveLength(0);
    await waitFor(() => expect(getSession).toHaveBeenCalled());
  });

  it("passe à « Connexion en cours… » (occupé, désactivé) et ignore le double clic", async () => {
    render(<CarteConnexion />);
    const bouton = screen.getByRole("button", { name: "Continuer avec GitHub" });
    await act(async () => {
      bouton.click();
      bouton.click();
    });
    expect(signInWithOAuth).toHaveBeenCalledTimes(1);
    expect(signInWithOAuth.mock.calls[0][0]).toMatchObject({
      provider: "github",
      options: { redirectTo: `${window.location.origin}/auth/callback` },
    });
    const occupe = screen.getByRole("button", { name: "Connexion en cours…" });
    expect(occupe.getAttribute("aria-busy")).toBe("true");
    expect((occupe as HTMLButtonElement).disabled).toBe(true);
  });

  it("échec du démarrage : bandeau d'échec et bouton réactivé", async () => {
    signInWithOAuth.mockResolvedValue({ error: new Error("x") });
    render(<CarteConnexion />);
    await act(async () => {
      screen.getByRole("button", { name: "Continuer avec GitHub" }).click();
    });
    expect(screen.getByRole("alert").textContent).toContain("La connexion a échoué. Réessayez.");
    const bouton = screen.getByRole("button", { name: "Continuer avec GitHub" }) as HTMLButtonElement;
    expect(bouton.disabled).toBe(false);
  });

  it.each([
    ["echec", "La connexion a échoué. Réessayez."],
    ["EMAIL_ABSENT", MESSAGES_ERREURS.EMAIL_ABSENT],
  ] as const)("affiche le message de retour %s sous le bouton", async (code, texte) => {
    poserMessageConnexion(code);
    render(<CarteConnexion />);
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain(texte));
    expect(screen.getByRole("alert").textContent).not.toContain("expiré");
  });

  it("RATE_LIMITED : message d'attente de connexion sans adresse non autorisée", async () => {
    poserMessageConnexion("RATE_LIMITED");
    render(<CarteConnexion />);
    const texte = (await screen.findByRole("alert")).textContent ?? "";
    expect(texte).toContain("Patientez");
    expect(texte.toLowerCase()).not.toMatch(/adresse|autoris/);
  });

  it("COMPTE_SUPPRIME : « Votre compte a été supprimé. » dans une région role=status, sans alerte ni icône d'erreur", async () => {
    poserMessageConnexion("COMPTE_SUPPRIME");
    render(<CarteConnexion />);
    const statut = await screen.findByRole("status");
    expect(statut.textContent).toBe("Votre compte a été supprimé.");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(statut.className).not.toContain("danger");
  });

  it("ignore un paramètre retour externe et mémorise un retour interne", async () => {
    window.history.pushState({}, "", "/?retour=https://x.fr");
    const { unmount } = render(<CarteConnexion />);
    expect(lireRetour()).toBeNull();
    unmount();
    window.history.pushState({}, "", "/?retour=/sessions/3");
    render(<CarteConnexion />);
    await waitFor(() => expect(lireRetour()).toBe("/sessions/3"));
  });

  it("déjà connecté : redirige vers l'espace sans GitHub", async () => {
    getSession.mockResolvedValue({ data: { session: { access_token: "t" } } });
    requete.mockResolvedValue({ id: "u", email: "a@example.invalid", nom: null, actif: true, role: "administrateur" });
    render(<CarteConnexion />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/admin"));
    expect(signInWithOAuth).not.toHaveBeenCalled();
  });

  it("clic pendant la vérification « déjà connecté » : pas de redirection automatique", async () => {
    getSession.mockResolvedValue({ data: { session: { access_token: "t" } } });
    let resoudre: (v: unknown) => void = () => {};
    requete.mockReturnValue(new Promise((r) => (resoudre = r)));
    render(<CarteConnexion />);
    await waitFor(() => expect(requete).toHaveBeenCalled());
    await act(async () => {
      screen.getByRole("button", { name: "Continuer avec GitHub" }).click();
    });
    await act(async () => {
      resoudre({ id: "u", email: "a@example.invalid", nom: null, actif: true, role: "etudiant" });
    });
    expect(signInWithOAuth).toHaveBeenCalledTimes(1);
    expect(replace).not.toHaveBeenCalled();
  });

  it("déjà connecté mais compte désactivé : écran Accès refusé", async () => {
    getSession.mockResolvedValue({ data: { session: { access_token: "t" } } });
    requete.mockRejectedValue(new ErreurApi("COMPTE_DESACTIVE", 403));
    render(<CarteConnexion />);
    expect(await screen.findByText("Votre compte a été désactivé. Contactez votre administration.")).toBeTruthy();
  });

  it("variante expirée : message d'expiration et « Se reconnecter »", async () => {
    render(<CarteConnexion variante="expiree" />);
    expect(screen.getByText("Votre connexion a expiré. Reconnectez-vous.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Se reconnecter" })).toBeTruthy();
    await act(async () => {
      screen.getByRole("button", { name: "Se reconnecter" }).click();
    });
    expect(signInWithOAuth).toHaveBeenCalledTimes(1);
    expect(getSession).not.toHaveBeenCalled();
  });

  it("n'emploie jamais le mot session ni de point d'exclamation", () => {
    const { container } = render(<CarteConnexion variante="expiree" />);
    expect(container.textContent?.toLowerCase()).not.toContain("session");
    expect(container.textContent).not.toContain("!");
  });
});
