import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const appelerApi = vi.fn();
const deconnecter = vi.fn();
vi.mock("@/lib/auth/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/auth/session")>()),
  appelerApi: (...args: unknown[]) => appelerApi(...args),
  deconnecter: () => deconnecter(),
}));

import { ErreurApi } from "@/lib/api/client";
import { memoriserProfil, purgerProfil, type Profil } from "@/lib/auth/session";
import { reinitialiserEnregistrement } from "@/lib/theme/enregistrement";
import { lireModeCache, reinitialiserMode } from "@/lib/theme/mode";
import { simulerSysteme } from "@/lib/theme/test-utils";
import { Parametres } from "./parametres";

const sombre = () => document.documentElement.classList.contains("dark");
const PROFIL: Profil = {
  id: "00000000-0000-0000-0000-000000000001",
  email: "a@example.com",
  nom: null,
  actif: true,
  role: "etudiant",
  mode_affichage: "systeme",
  information_vue: true,
};
const CONSERVATION =
  "Vos questions sont conservées jusqu'à ce que vous les supprimiez. L'administration n'y a pas accès. Pour fonctionner, Ragsco fait appel à des prestataires (réponses, recherche web, hébergement) ; les traces techniques sont masquées. Vous pouvez supprimer votre compte depuis les Paramètres : vos sessions disparaissent aussitôt, puis des sauvegardes sous 30 jours.";
const AVERTISSEMENT ="La préférence n'a pas pu être enregistrée.";

beforeEach(() => {
  reinitialiserEnregistrement();
  simulerSysteme(true);
  document.documentElement.classList.add("dark");
});
afterEach(() => {
  cleanup();
  purgerProfil();
  reinitialiserMode();
  reinitialiserEnregistrement();
  window.localStorage.clear();
  document.documentElement.classList.remove("dark");
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe("Paramètres", () => {
  it("propose Clair, Sombre et Système ; Système est actif par défaut avec une coche", () => {
    render(<Parametres />);
    expect(screen.getByRole("heading", { name: "Paramètres" })).toBeTruthy();
    const radios = screen.getAllByRole("radio");
    expect(radios.map((r) => (r as HTMLInputElement).value)).toEqual(["clair", "sombre", "systeme"]);
    const systeme = screen.getByRole("radio", { name: /Système/ }) as HTMLInputElement;
    expect(systeme.checked).toBe(true);
    // L'état actif n'est pas porté par la couleur seule : coche et libellé « Actif ».
    const etiquette = systeme.closest("label") as HTMLElement;
    expect(etiquette.querySelector("svg.lucide-check")).toBeTruthy();
    expect(etiquette.textContent).toContain("Actif");
    const clair = screen.getByRole("radio", { name: /^Clair/ }) as HTMLInputElement;
    expect(clair.closest("label")?.textContent).not.toContain("Actif");
  });

  it("« Clair » s'applique aussitôt et s'enregistre dans le profil", async () => {
    appelerApi.mockResolvedValue({ mode_affichage: "clair" });
    render(<Parametres />);
    fireEvent.click(screen.getByRole("radio", { name: /^Clair/ }));
    expect(sombre()).toBe(false);
    expect(lireModeCache()).toBe("clair");
    expect((screen.getByRole("radio", { name: /^Clair/ }) as HTMLInputElement).checked).toBe(true);
    await waitFor(() => expect(appelerApi).toHaveBeenCalledTimes(1));
    expect(appelerApi.mock.calls[0][0]).toBe("/api/v1/me");
    expect(appelerApi.mock.calls[0][1]).toMatchObject({ method: "PATCH", body: { mode_affichage: "clair" } });
    expect(screen.queryByText(AVERTISSEMENT)).toBeNull();
  });

  it("échec d'enregistrement : mode conservé, avertissement avec icône, sans rouge", async () => {
    appelerApi.mockRejectedValue(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    render(<Parametres />);
    fireEvent.click(screen.getByRole("radio", { name: /^Clair/ }));
    const message = await screen.findByText(AVERTISSEMENT);
    expect(sombre()).toBe(false);
    expect(lireModeCache()).toBe("clair");
    const bloc = message.closest("p") as HTMLElement;
    expect(bloc.closest('[role="status"]')).toBeTruthy();
    expect(bloc.querySelector("svg.lucide-triangle-alert")).toBeTruthy();
    expect(bloc.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
    expect(bloc.outerHTML).not.toMatch(/danger|red/);
  });

  it("réseau muet : l'avertissement apparaît après 15 s (temps simulé), mode conservé", async () => {
    vi.useFakeTimers();
    try {
      appelerApi.mockImplementation(
        (_: string, o: { signal: AbortSignal }) =>
          new Promise((_ok, ko) => o.signal.addEventListener("abort", () => ko(new Error("abandon")))),
      );
      render(<Parametres />);
      fireEvent.click(screen.getByRole("radio", { name: /^Clair/ }));
      await vi.advanceTimersByTimeAsync(14_000);
      expect(screen.queryByText(AVERTISSEMENT)).toBeNull();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1_000);
      });
      expect(screen.getByText(AVERTISSEMENT)).toBeTruthy();
      expect(sombre()).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });

  it("l'avertissement disparaît au choix suivant", async () => {
    appelerApi.mockRejectedValueOnce(new Error("réseau")).mockResolvedValueOnce({});
    render(<Parametres />);
    fireEvent.click(screen.getByRole("radio", { name: /^Clair/ }));
    await screen.findByText(AVERTISSEMENT);
    fireEvent.click(screen.getByRole("radio", { name: /^Sombre/ }));
    await waitFor(() => expect(screen.queryByText(AVERTISSEMENT)).toBeNull());
    expect(sombre()).toBe(true);
  });

  it("connexion expirée : pas d'avertissement (l'écran dédié prend le relais)", async () => {
    appelerApi.mockRejectedValue(new ErreurApi("CONNEXION_EXPIREE", 401));
    render(<Parametres />);
    fireEvent.click(screen.getByRole("radio", { name: /^Clair/ }));
    await waitFor(() => expect(appelerApi).toHaveBeenCalled());
    await Promise.resolve();
    expect(screen.queryByText(AVERTISSEMENT)).toBeNull();
  });

  it("« Se déconnecter » applique la déconnexion", () => {
    deconnecter.mockResolvedValue(undefined);
    render(<Parametres />);
    fireEvent.click(screen.getByRole("button", { name: "Se déconnecter" }));
    expect(deconnecter).toHaveBeenCalledTimes(1);
  });

  describe("Vos données et leur conservation", () => {
    it("Étudiant : lien à divulgation (aria), texte exact avec la phrase de suppression de compte (story 8.1)", () => {
      memoriserProfil(PROFIL);
      render(<Parametres />);
      const lien = screen.getByRole("button", { name: "Vos données et leur conservation" });
      expect(lien.getAttribute("aria-expanded")).toBe("false");
      const idTexte = lien.getAttribute("aria-controls") as string;
      expect(document.getElementById(idTexte)?.hidden).toBe(true);
      fireEvent.click(lien);
      expect(lien.getAttribute("aria-expanded")).toBe("true");
      const texte = screen.getByText(CONSERVATION);
      expect(texte.hidden).toBe(false);
      expect(texte.id).toBe(idTexte);
      expect(texte.textContent).not.toContain("!");
      expect(texte.textContent).toContain(
        "Vous pouvez supprimer votre compte depuis les Paramètres : vos sessions disparaissent aussitôt, puis des sauvegardes sous 30 jours.",
      );
      fireEvent.click(lien);
      expect(lien.getAttribute("aria-expanded")).toBe("false");
      expect(texte.hidden).toBe(true);
    });

    it("profil reçu après le montage : le lien apparaît", () => {
      render(<Parametres />);
      expect(screen.queryByRole("button", { name: "Vos données et leur conservation" })).toBeNull();
      act(() => memoriserProfil(PROFIL));
      expect(screen.getByRole("button", { name: "Vos données et leur conservation" })).toBeTruthy();
    });

    it("Administrateur : pas de lien", () => {
      memoriserProfil({ ...PROFIL, role: "administrateur" });
      render(<Parametres />);
      expect(screen.queryByRole("button", { name: "Vos données et leur conservation" })).toBeNull();
      expect(screen.getByRole("radiogroup")).toBeTruthy();
      expect(screen.getByRole("button", { name: "Se déconnecter" })).toBeTruthy();
    });
  });
});
