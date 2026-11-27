import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const appelerApi = vi.fn();
vi.mock("@/lib/auth/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/auth/session")>()),
  appelerApi: (...args: unknown[]) => appelerApi(...args),
}));

import { ErreurApi } from "@/lib/api/client";
import { lireProfilEnCache, memoriserProfil, purgerProfil, type Profil } from "@/lib/auth/session";
import { EncadreInformation, reinitialiserEnvoiInformation } from "./encadre-information";

const PROFIL: Profil = {
  id: "00000000-0000-0000-0000-000000000001",
  email: "a@example.com",
  nom: null,
  actif: true,
  role: "etudiant",
  mode_affichage: "systeme",
  information_vue: false,
};
const TEXTE = "Les réponses sont générées par une IA et peuvent contenir des erreurs.";
const ECHEC = "Votre confirmation n'a pas pu être enregistrée. Réessayez.";

afterEach(() => {
  cleanup();
  purgerProfil();
  reinitialiserEnvoiInformation();
  vi.clearAllMocks();
});

describe("EncadreInformation", () => {
  it("s'affiche pour un Étudiant qui n'a pas vu l'information, non bloquant, avec icône info", () => {
    memoriserProfil(PROFIL);
    render(<EncadreInformation />);
    const encadre = screen.getByRole("complementary");
    expect(encadre.textContent).toContain(TEXTE);
    expect(encadre.querySelector("svg.lucide-info")?.getAttribute("aria-hidden")).toBe("true");
    expect(encadre.className).toContain("bg-surface");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByRole("button", { name: "J'ai compris" })).toBeTruthy();
    expect(encadre.textContent).not.toContain("!");
  });

  it("n'apparaît pas si l'information est déjà vue", () => {
    memoriserProfil({ ...PROFIL, information_vue: true });
    render(<EncadreInformation />);
    expect(screen.queryByText(TEXTE)).toBeNull();
  });

  it("n'apparaît jamais pour un Administrateur ni sans profil", () => {
    memoriserProfil({ ...PROFIL, role: "administrateur" });
    const { unmount } = render(<EncadreInformation />);
    expect(screen.queryByText(TEXTE)).toBeNull();
    unmount();
    purgerProfil();
    render(<EncadreInformation />);
    expect(screen.queryByText(TEXTE)).toBeNull();
  });

  it("« J'ai compris » masque aussitôt (avant la réponse), envoie un POST sans corps et met le profil à jour", async () => {
    memoriserProfil(PROFIL);
    let terminer: () => void = () => {};
    appelerApi.mockReturnValue(new Promise<void>((ok) => (terminer = ok)));
    render(<EncadreInformation />);
    fireEvent.click(screen.getByRole("button", { name: "J'ai compris" }));
    expect(screen.queryByText(TEXTE)).toBeNull(); // optimiste : requête encore en cours
    expect(appelerApi).toHaveBeenCalledTimes(1);
    expect(appelerApi).toHaveBeenCalledWith("/api/v1/me/information-vue", { method: "POST" });
    expect(lireProfilEnCache()?.information_vue).toBe(true); // optimiste, avant la réponse
    await act(async () => terminer());
    expect(lireProfilEnCache()?.information_vue).toBe(true);
    cleanup();
    render(<EncadreInformation />); // nouvelle navigation dans la session : plus d'encadré
    expect(screen.queryByText(TEXTE)).toBeNull();
  });

  it("double clic : une seule requête", () => {
    memoriserProfil(PROFIL);
    appelerApi.mockReturnValue(new Promise(() => {}));
    render(<EncadreInformation />);
    const bouton = screen.getByRole("button", { name: "J'ai compris" });
    fireEvent.click(bouton);
    fireEvent.click(bouton);
    expect(appelerApi).toHaveBeenCalledTimes(1);
  });

  it("échec : l'encadré revient, avertissement avec icône sans rouge, réessai possible", async () => {
    memoriserProfil(PROFIL);
    appelerApi.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503)).mockResolvedValueOnce(undefined);
    render(<EncadreInformation />);
    fireEvent.click(screen.getByRole("button", { name: "J'ai compris" }));
    const message = await screen.findByText(ECHEC);
    expect(screen.getByText(TEXTE)).toBeTruthy();
    const bloc = message.closest("p") as HTMLElement;
    expect(bloc.closest('[role="status"]')).toBeTruthy();
    expect(bloc.querySelector("svg.lucide-triangle-alert")?.getAttribute("aria-hidden")).toBe("true");
    expect(bloc.outerHTML).not.toMatch(/danger|red/);
    expect(lireProfilEnCache()?.information_vue).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "J'ai compris" }));
    expect(screen.queryByText(TEXTE)).toBeNull();
    await waitFor(() => expect(appelerApi).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(lireProfilEnCache()?.information_vue).toBe(true));
    expect(screen.queryByText(ECHEC)).toBeNull();
  });

  it("connexion expirée : pas d'avertissement (l'écran dédié prend le relais)", async () => {
    memoriserProfil(PROFIL);
    appelerApi.mockRejectedValue(new ErreurApi("CONNEXION_EXPIREE", 401));
    render(<EncadreInformation />);
    fireEvent.click(screen.getByRole("button", { name: "J'ai compris" }));
    await waitFor(() => expect(appelerApi).toHaveBeenCalled());
    await Promise.resolve();
    expect(screen.queryByText(ECHEC)).toBeNull();
  });

  it("le profil arrive après le montage : l'encadré apparaît", () => {
    render(<EncadreInformation />);
    expect(screen.queryByText(TEXTE)).toBeNull();
    act(() => memoriserProfil(PROFIL));
    expect(screen.getByText(TEXTE)).toBeTruthy();
  });

  it("remontage pendant l'envoi : pas de réaffichage ni de second POST", () => {
    memoriserProfil(PROFIL);
    appelerApi.mockReturnValue(new Promise(() => {}));
    const { unmount } = render(<EncadreInformation />);
    fireEvent.click(screen.getByRole("button", { name: "J'ai compris" }));
    unmount();
    render(<EncadreInformation />);
    expect(screen.queryByText(TEXTE)).toBeNull();
    expect(appelerApi).toHaveBeenCalledTimes(1);
  });

  it("échec après démontage : le profil du même identifiant est restauré", async () => {
    memoriserProfil(PROFIL);
    let echouer: (e: unknown) => void = () => {};
    appelerApi.mockReturnValue(new Promise((_ok, ko) => (echouer = ko)));
    const { unmount } = render(<EncadreInformation />);
    fireEvent.click(screen.getByRole("button", { name: "J'ai compris" }));
    unmount();
    await act(async () => echouer(new ErreurApi("SERVICE_INDISPONIBLE", 503)));
    expect(lireProfilEnCache()?.information_vue).toBe(false);
  });

  it("échec alors qu'un autre profil est en cache : rien n'est restauré", async () => {
    memoriserProfil(PROFIL);
    let echouer: (e: unknown) => void = () => {};
    appelerApi.mockReturnValue(new Promise((_ok, ko) => (echouer = ko)));
    render(<EncadreInformation />);
    fireEvent.click(screen.getByRole("button", { name: "J'ai compris" }));
    const autre = { ...PROFIL, id: "00000000-0000-0000-0000-000000000002", information_vue: true };
    act(() => memoriserProfil(autre));
    await act(async () => echouer(new ErreurApi("SERVICE_INDISPONIBLE", 503)));
    expect(lireProfilEnCache()).toEqual(autre);
  });

  it("réussite alors qu'un autre profil est en cache : rien n'est écrit pour lui", async () => {
    memoriserProfil(PROFIL);
    let terminer: () => void = () => {};
    appelerApi.mockReturnValue(new Promise<void>((ok) => (terminer = ok)));
    render(<EncadreInformation />);
    fireEvent.click(screen.getByRole("button", { name: "J'ai compris" }));
    const autre = { ...PROFIL, id: "00000000-0000-0000-0000-000000000002" };
    act(() => memoriserProfil(autre));
    await act(async () => terminer());
    expect(lireProfilEnCache()).toEqual(autre);
  });

  it("compte désactivé : pas de message de réessai", async () => {
    memoriserProfil(PROFIL);
    appelerApi.mockRejectedValue(new ErreurApi("COMPTE_DESACTIVE", 403));
    render(<EncadreInformation />);
    fireEvent.click(screen.getByRole("button", { name: "J'ai compris" }));
    await waitFor(() => expect(appelerApi).toHaveBeenCalled());
    await act(async () => {});
    expect(screen.queryByText(ECHEC)).toBeNull();
  });
});
