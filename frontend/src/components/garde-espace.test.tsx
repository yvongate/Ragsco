import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const replace = vi.fn();
const getSession = vi.fn();
const signOut = vi.fn();
const appelerApi = vi.fn();

// Routeur stable, comme dans Next.js : un nouvel objet à chaque rendu relancerait la garde.
const routeur = { replace };
vi.mock("next/navigation", () => ({ useRouter: () => routeur, usePathname: () => "/accueil" }));
vi.mock("@/lib/auth/supabase", () => ({ clientSupabase: () => ({ auth: { getSession, signOut } }) }));
vi.mock("@/lib/auth/navigation", () => ({ aller: vi.fn() }));
vi.mock("@/lib/auth/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/auth/session")>()),
  appelerApi: (...args: unknown[]) => appelerApi(...args),
}));

import Application from "@/app/(application)/layout";
import EspaceAdministrateur from "@/app/(application)/(admin)/layout";
import EspaceCommun from "@/app/(application)/(commun)/layout";
import EspaceEtudiant from "@/app/(application)/(student)/layout";
import { ErreurApi } from "@/lib/api/client";
import { memoriserProfil, purgerProfil } from "@/lib/auth/session";
import { choisirMode, reinitialiserEnregistrement } from "@/lib/theme/enregistrement";
import { CLE_CACHE_MODE, reinitialiserMode } from "@/lib/theme/mode";
import { simulerSysteme } from "@/lib/theme/test-utils";

const PROFIL = {
  id: "u",
  email: "a@example.invalid",
  nom: null,
  actif: true,
  role: "etudiant" as const,
  mode_affichage: "systeme" as const,
  information_vue: true,
};
const ADMIN = { ...PROFIL, role: "administrateur" as const };

const avecMe = (me: unknown, acces: () => Promise<unknown> = async () => undefined) =>
  appelerApi.mockImplementation(async (chemin: string) => (chemin === "/api/v1/me" ? me : acces()));

const Etudiant = ({ c = "contenu" }) => (
  <Application>
    <EspaceEtudiant>{c}</EspaceEtudiant>
  </Application>
);
const Admin = () => (
  <Application>
    <EspaceAdministrateur>contenu</EspaceAdministrateur>
  </Application>
);
const Commun = () => (
  <Application>
    <EspaceCommun>contenu</EspaceCommun>
  </Application>
);
const sansCoquille = () => {
  expect(screen.queryByTestId("entete-mobile")).toBeNull();
  expect(screen.queryByTestId("barre-laterale")).toBeNull();
};

beforeEach(() => {
  simulerSysteme(false);
  purgerProfil();
  reinitialiserMode();
  reinitialiserEnregistrement();
  getSession.mockResolvedValue({ data: { session: { access_token: "t" } } });
  signOut.mockResolvedValue({ error: null });
});
afterEach(() => {
  cleanup();
  purgerProfil();
  reinitialiserMode();
  reinitialiserEnregistrement();
  window.sessionStorage.clear();
  window.localStorage.clear();
  document.documentElement.classList.remove("dark");
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe("layout (student)", () => {
  it("Étudiant : contenu dans la coquille, navigation issue de /me", async () => {
    avecMe(PROFIL);
    render(<Etudiant />);
    expect(await screen.findByText("contenu")).toBeTruthy();
    expect(appelerApi).toHaveBeenCalledWith("/api/v1/me");
    expect(screen.getAllByRole("link", { name: "Nouvelle session" }).length).toBeGreaterThan(0);
  });

  it("Administrateur sur /accueil : redirigé vers /admin sans afficher le contenu", async () => {
    avecMe(ADMIN);
    render(<Etudiant />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/admin"));
    expect(screen.queryByText("contenu")).toBeNull();
  });
});

describe("layout (admin)", () => {
  it("Administrateur : /admin/acces puis contenu et entrée « Tableau de bord »", async () => {
    avecMe(ADMIN);
    render(<Admin />);
    expect(await screen.findByText("contenu")).toBeTruthy();
    expect(appelerApi).toHaveBeenCalledWith("/api/v1/admin/acces");
    expect(screen.getAllByRole("link", { name: "Tableau de bord" }).length).toBeGreaterThan(0);
  });

  it("profil Étudiant sur /admin : 403 ACCES_REFUSE, « Accès refusé » sans coquille", async () => {
    avecMe(PROFIL, async () => {
      throw new ErreurApi("ACCES_REFUSE", 403);
    });
    render(<Admin />);
    expect(await screen.findByText("Cette page est réservée à l'administration.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Retour à l'accueil" })).toBeTruthy();
    expect(screen.queryByText("contenu")).toBeNull();
    sansCoquille();
  });
});

describe("layout (commun)", () => {
  it("/parametres sans session locale : retour à /, aucune coquille", async () => {
    getSession.mockResolvedValue({ data: { session: null } });
    render(<Commun />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
    expect(appelerApi).not.toHaveBeenCalled();
    sansCoquille();
    expect(screen.queryByText("contenu")).toBeNull();
  });

  it("tout rôle est accepté, sans redirection", async () => {
    avecMe(ADMIN);
    render(<Commun />);
    expect(await screen.findByText("contenu")).toBeTruthy();
    expect(replace).not.toHaveBeenCalled();
  });
});

describe("GardeApplication", () => {
  it("chargement : coquille en squelettes, sans nom, rôle ni navigation, même avec un profil en cache", () => {
    memoriserProfil({ ...ADMIN, nom: "Mme Diallo" });
    appelerApi.mockReturnValue(new Promise(() => {}));
    render(<Admin />);
    return screen.findByRole("status", { name: "Chargement du profil" }).then(() => {
      expect(screen.queryByText("Mme Diallo")).toBeNull();
      expect(screen.queryByRole("link", { name: "Tableau de bord" })).toBeNull();
      expect(screen.queryByRole("link", { name: "Nouvelle session" })).toBeNull();
      expect(screen.queryByText("contenu")).toBeNull();
      expect(appelerApi).not.toHaveBeenCalledWith("/api/v1/admin/acces");
    });
  });

  it("la coquille persiste quand le contenu change (un seul GET /me)", async () => {
    avecMe(PROFIL);
    const { rerender } = render(<Etudiant c="page 1" />);
    await screen.findByText("page 1");
    const barre = screen.getByTestId("barre-laterale");
    rerender(<Etudiant c="page 2" />);
    expect(screen.getByText("page 2")).toBeTruthy();
    expect(screen.getByTestId("barre-laterale")).toBe(barre);
    expect(appelerApi.mock.calls.filter(([c]) => c === "/api/v1/me")).toHaveLength(1);
  });

  it("/me vide : écran d'erreur avec « Réessayer », sans coquille", async () => {
    avecMe(undefined);
    render(<Etudiant />);
    expect((await screen.findByRole("alert")).textContent).toContain("Quelque chose s'est mal passé");
    expect(screen.getByRole("button", { name: "Réessayer" })).toBeTruthy();
    sansCoquille();
    expect(screen.queryByText("contenu")).toBeNull();
  });

  it("COMPTE_DESACTIVE : écran dédié avec « Changer de compte », sans coquille", async () => {
    appelerApi.mockRejectedValue(new ErreurApi("COMPTE_DESACTIVE", 403));
    render(<Etudiant />);
    expect(await screen.findByRole("button", { name: "Changer de compte" })).toBeTruthy();
    expect(screen.queryByText("Retour à l'accueil")).toBeNull();
    sansCoquille();
  });

  it("CONNEXION_EXPIREE : aucune coquille", async () => {
    appelerApi.mockRejectedValue(new ErreurApi("CONNEXION_EXPIREE", 401));
    render(<Etudiant />);
    await waitFor(() => expect(appelerApi).toHaveBeenCalled());
    await Promise.resolve();
    sansCoquille();
    expect(screen.queryByText("contenu")).toBeNull();
  });

  it("EMAIL_ABSENT : session purgée, retour à / avec le message dédié", async () => {
    appelerApi.mockRejectedValue(new ErreurApi("EMAIL_ABSENT", 403));
    render(<Etudiant />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
    expect(signOut).toHaveBeenCalledWith({ scope: "local" });
    expect(window.sessionStorage.getItem("ragsco:message-connexion")).toBe("EMAIL_ABSENT");
  });

  it("sans session locale : retour à /, jamais d'en-tête de coquille", async () => {
    getSession.mockResolvedValue({ data: { session: null } });
    render(<Etudiant />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
    expect(appelerApi).not.toHaveBeenCalled();
    sansCoquille();
  });

  it("erreur inattendue : message de repli, jamais un texte de refus", async () => {
    appelerApi.mockRejectedValue(new ErreurApi("ERREUR_INCONNUE", 500));
    render(<Etudiant />);
    expect((await screen.findByRole("alert")).textContent).toContain("Quelque chose s'est mal passé");
    const recharger = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload: recharger });
    screen.getByRole("button", { name: "Réessayer" }).click();
    expect(recharger).toHaveBeenCalledTimes(1);
  });

  it("profil de l'API : le mode d'affichage est appliqué", async () => {
    avecMe({ ...PROFIL, mode_affichage: "sombre" });
    render(<Etudiant />);
    await screen.findByText("contenu");
    expect(document.documentElement.classList.contains("dark")).toBe(true);
  });

  it("mode local en attente (PATCH échoué) : le mode du profil n'est pas appliqué, l'enregistrement est retenté", async () => {
    // Premier PATCH en échec : le choix « clair » reste local.
    appelerApi.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    await expect(choisirMode("clair")).rejects.toBeInstanceOf(ErreurApi);
    avecMe({ ...PROFIL, mode_affichage: "sombre" });
    render(<Etudiant />);
    await screen.findByText("contenu");
    expect(document.documentElement.classList.contains("dark")).toBe(false);
    expect(window.localStorage.getItem(CLE_CACHE_MODE)).toBe("clair");
    await waitFor(() =>
      expect(appelerApi).toHaveBeenCalledWith(
        "/api/v1/me",
        expect.objectContaining({ method: "PATCH", body: { mode_affichage: "clair" } }),
      ),
    );
  });

  it("réponse /me périmée (choix local survenu pendant la requête) : ignorée", async () => {
    let fin: (p: unknown) => void = () => {};
    appelerApi.mockImplementation((chemin: string, options?: { method?: string }) => {
      if (chemin === "/api/v1/me" && options?.method === "PATCH") return Promise.resolve(PROFIL);
      return new Promise((r) => (fin = r));
    });
    render(<Etudiant />);
    await waitFor(() => expect(appelerApi).toHaveBeenCalledWith("/api/v1/me"));
    await choisirMode("clair");
    fin({ ...PROFIL, mode_affichage: "sombre" });
    await screen.findByText("contenu");
    expect(document.documentElement.classList.contains("dark")).toBe(false);
    expect(window.localStorage.getItem(CLE_CACHE_MODE)).toBe("clair");
  });
});
