import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const replace = vi.fn();
const traiter = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));
vi.mock("@/lib/auth/callback", () => ({ traiterRetourGithub: (...a: unknown[]) => traiter(...a) }));
vi.mock("@/lib/auth/supabase", () => ({ clientSupabase: () => ({ auth: { signOut: vi.fn() } }) }));
vi.mock("@/lib/auth/navigation", () => ({ aller: vi.fn() }));

import { CallbackConnexion } from "./callback-connexion";

afterEach(() => {
  cleanup();
  window.sessionStorage.clear();
  vi.clearAllMocks();
});

describe("CallbackConnexion", () => {
  it("connecté : redirige vers la destination", async () => {
    window.history.pushState({}, "", "/auth/callback?code=ok1");
    traiter.mockResolvedValue({ type: "connecte", destination: "/accueil" });
    render(<CallbackConnexion />);
    expect(screen.getByRole("status").textContent).toBe("Connexion en cours…");
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/accueil"));
  });

  it("échec : retour à / avec le message posé", async () => {
    window.history.pushState({}, "", "/auth/callback?error=access_denied");
    traiter.mockResolvedValue({ type: "retour-connexion", message: "echec" });
    render(<CallbackConnexion />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
    expect(window.sessionStorage.getItem("ragsco:message-connexion")).toBe("echec");
  });

  it("compte désactivé : écran Accès refusé sans redirection", async () => {
    window.history.pushState({}, "", "/auth/callback?code=ok2");
    traiter.mockResolvedValue({ type: "desactive" });
    render(<CallbackConnexion />);
    expect(await screen.findByRole("button", { name: "Changer de compte" })).toBeTruthy();
    expect(replace).not.toHaveBeenCalled();
  });

  it("n'échange le code qu'une fois si l'effet est rejoué", async () => {
    window.history.pushState({}, "", "/auth/callback?code=ok3");
    traiter.mockResolvedValue({ type: "connecte", destination: "/accueil" });
    const { unmount } = render(<CallbackConnexion />);
    unmount();
    render(<CallbackConnexion />);
    await waitFor(() => expect(replace).toHaveBeenCalled());
    expect(traiter).toHaveBeenCalledTimes(1);
  });
});
