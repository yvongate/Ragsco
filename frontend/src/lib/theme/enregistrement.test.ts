import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const appelerApi = vi.fn();
vi.mock("@/lib/auth/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/auth/session")>()),
  appelerApi: (...args: unknown[]) => appelerApi(...args),
}));

import { ErreurApi } from "@/lib/api/client";
import { lireProfilEnCache, purgerProfil } from "@/lib/auth/session";
import {
  appliquerModeDuProfil,
  choisirMode,
  reinitialiserEnregistrement,
  versionDuChoix,
} from "./enregistrement";
import { lireModeCache, reinitialiserMode } from "./mode";
import { simulerSysteme } from "./test-utils";

const PROFIL = {
  id: "u",
  email: "a@example.invalid",
  nom: null,
  actif: true,
  role: "etudiant" as const,
  mode_affichage: "clair" as const,
};

beforeEach(() => {
  simulerSysteme(true);
  document.documentElement.classList.add("dark");
});
afterEach(() => {
  reinitialiserMode();
  reinitialiserEnregistrement();
  purgerProfil();
  window.localStorage.clear();
  document.documentElement.classList.remove("dark");
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe("choisirMode", () => {
  it("applique aussitôt, met en cache puis envoie le PATCH typé", async () => {
    let fin: (p: unknown) => void = () => {};
    appelerApi.mockReturnValue(new Promise((r) => (fin = r)));
    const attente = choisirMode("clair");
    // Appliqué avant la réponse du serveur.
    expect(document.documentElement.classList.contains("dark")).toBe(false);
    expect(lireModeCache()).toBe("clair");
    expect(appelerApi).toHaveBeenCalledTimes(1);
    const [chemin, options] = appelerApi.mock.calls[0];
    expect(chemin).toBe("/api/v1/me");
    expect(options).toMatchObject({ method: "PATCH", body: { mode_affichage: "clair" } });
    fin(PROFIL);
    await attente;
    expect(lireProfilEnCache()).toEqual(PROFIL);
  });

  it("échec : rejette, mais le mode reste appliqué et en cache", async () => {
    appelerApi.mockRejectedValue(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    await expect(choisirMode("clair")).rejects.toBeInstanceOf(ErreurApi);
    expect(document.documentElement.classList.contains("dark")).toBe(false);
    expect(lireModeCache()).toBe("clair");
  });

  it("le profil reçu de GET /api/v1/me met à jour le cache et le mode", () => {
    appliquerModeDuProfil({ mode_affichage: "sombre" });
    expect(lireModeCache()).toBe("sombre");
    expect(document.documentElement.classList.contains("dark")).toBe(true);
  });

  it("transmet un AbortSignal à appelerApi (sans AbortSignal.timeout)", async () => {
    const original = AbortSignal.timeout;
    // @ts-expect-error simulation d'un environnement sans AbortSignal.timeout
    delete AbortSignal.timeout;
    try {
      appelerApi.mockResolvedValue(PROFIL);
      await choisirMode("clair");
      expect(appelerApi.mock.calls[0][1].signal).toBeInstanceOf(AbortSignal);
    } finally {
      AbortSignal.timeout = original;
    }
  });

  it("abandonne l'enregistrement après 15 s (temps simulé)", async () => {
    vi.useFakeTimers();
    try {
      appelerApi.mockImplementation(
        (_: string, o: { signal: AbortSignal }) =>
          new Promise((_ok, ko) => o.signal.addEventListener("abort", () => ko(new Error("abandon")))),
      );
      const attente = choisirMode("clair");
      const resultat = expect(attente).rejects.toThrow("abandon");
      await vi.advanceTimersByTimeAsync(14_999);
      expect(appelerApi.mock.calls[0][1].signal.aborted).toBe(false);
      await vi.advanceTimersByTimeAsync(1);
      await resultat;
    } finally {
      vi.useRealTimers();
    }
  });

  it("deux choix rapides : PATCH chaînés, seul le dernier mode est envoyé, dans l'ordre", async () => {
    const fins: Array<(p: unknown) => void> = [];
    appelerApi.mockImplementation(() => new Promise((r) => fins.push(r)));
    const a = choisirMode("clair");
    const b = choisirMode("sombre");
    const c = choisirMode("systeme");
    // Rien n'est envoyé en parallèle : un seul PATCH à la fois.
    await Promise.resolve();
    expect(appelerApi).toHaveBeenCalledTimes(1);
    expect(appelerApi.mock.calls[0][1].body).toEqual({ mode_affichage: "clair" });
    // Le premier est déjà parti ; les intermédiaires sont sautés, le dernier part ensuite.
    fins[0](PROFIL);
    await a;
    await vi.waitFor(() => expect(appelerApi).toHaveBeenCalledTimes(2));
    expect(appelerApi.mock.calls[1][1].body).toEqual({ mode_affichage: "systeme" });
    fins[1]({ ...PROFIL, mode_affichage: "systeme" });
    await Promise.all([b, c]);
    expect(appelerApi).toHaveBeenCalledTimes(2);
  });

  it("mode en attente : GET /me ne l'écrase pas, puis l'enregistrement est retenté", async () => {
    appelerApi.mockRejectedValueOnce(new Error("réseau"));
    await expect(choisirMode("clair")).rejects.toThrow();
    appelerApi.mockResolvedValue(PROFIL);
    appliquerModeDuProfil({ mode_affichage: "sombre" });
    expect(lireModeCache()).toBe("clair");
    expect(document.documentElement.classList.contains("dark")).toBe(false);
    await vi.waitFor(() => expect(appelerApi).toHaveBeenCalledTimes(2));
    expect(appelerApi.mock.calls[1][1].body).toEqual({ mode_affichage: "clair" });
    // Succès : le mode en attente est levé, le profil s'applique de nouveau.
    await vi.waitFor(() => {
      appliquerModeDuProfil({ mode_affichage: "sombre" });
      expect(lireModeCache()).toBe("sombre");
    });
  });

  it("réponse GET obtenue avant un choix local plus récent : ignorée", async () => {
    appelerApi.mockResolvedValue(PROFIL);
    const version = versionDuChoix();
    await choisirMode("clair");
    appliquerModeDuProfil({ mode_affichage: "sombre" }, version);
    expect(lireModeCache()).toBe("clair");
  });
});
