import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const signOut = vi.fn();
const aller = vi.fn();
vi.mock("@/lib/auth/supabase", () => ({ clientSupabase: () => ({ auth: { signOut } }) }));
vi.mock("@/lib/auth/navigation", () => ({ aller: (u: string) => aller(u) }));

import { enregistrerBrouillon, lireBrouillon } from "@/lib/brouillons";
import { AccesRefuse } from "./acces-refuse";

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.clearAllMocks();
});

describe("AccesRefuse", () => {
  it("variante administration : message et lien « Retour à l'accueil »", () => {
    render(<AccesRefuse variante="administration" />);
    expect(screen.getByRole("heading", { name: "Accès refusé" })).toBeTruthy();
    expect(screen.getByText("Cette page est réservée à l'administration.")).toBeTruthy();
    const lien = screen.getByRole("link", { name: "Retour à l'accueil" });
    expect(lien.getAttribute("href")).toBe("/accueil");
  });

  it("variante désactivé : « Changer de compte », jamais « Retour à l'accueil »", async () => {
    enregistrerBrouillon("s1", "garde");
    render(<AccesRefuse variante="desactive" />);
    expect(screen.getByText("Votre compte a été désactivé. Contactez votre administration.")).toBeTruthy();
    expect(screen.queryByText("Retour à l'accueil")).toBeNull();
    screen.getByRole("button", { name: "Changer de compte" }).click();
    await waitFor(() => expect(aller).toHaveBeenCalledWith("/"));
    expect(signOut).toHaveBeenCalledWith({ scope: "local" });
    expect(lireBrouillon("s1")).toBeNull();
  });

  it("n'emploie jamais les formulations proscrites", () => {
    const { container } = render(<AccesRefuse variante="administration" />);
    expect(container.textContent).not.toMatch(/Accès interdit|Accès non autorisé|session/i);
  });
});
