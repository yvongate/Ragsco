import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const appelerApi = vi.fn();
const purgerSessionLocale = vi.fn();
const aller = vi.fn();
vi.mock("./session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("./session")>()),
  appelerApi: (...args: unknown[]) => appelerApi(...args),
  purgerSessionLocale: () => purgerSessionLocale(),
}));
vi.mock("./navigation", () => ({ aller: (u: string) => aller(u) }));

import { ErreurApi } from "@/lib/api/client";
import { consommerMessageConnexion } from "./message-connexion";
import { effacerDonneesLocales, reinitialiserSuppressionCompte, supprimerCompte, terminerSuppressionCompte } from "./suppression-compte";

beforeEach(() => {
  reinitialiserSuppressionCompte();
  purgerSessionLocale.mockResolvedValue(undefined);
});
afterEach(() => {
  appelerApi.mockReset();
  vi.restoreAllMocks();
  vi.clearAllMocks();
  window.localStorage.clear();
  window.sessionStorage.clear();
});

describe("supprimerCompte", () => {
  it("204 : succès après un seul appel DELETE sans corps, sans rejeu automatique", async () => {
    appelerApi.mockResolvedValue(undefined);
    expect(await supprimerCompte()).toEqual({ ok: true });
    expect(appelerApi).toHaveBeenCalledTimes(1);
    expect(appelerApi).toHaveBeenCalledWith("/api/v1/me", { method: "DELETE", silencieux: true, sansRejeu: true });
  });

  it("503 AUTH_INDISPONIBLE puis 204 : succès après exactement deux appels", async () => {
    appelerApi.mockRejectedValueOnce(new ErreurApi("AUTH_INDISPONIBLE", 503)).mockResolvedValueOnce(undefined);
    expect(await supprimerCompte()).toEqual({ ok: true });
    expect(appelerApi).toHaveBeenCalledTimes(2);
  });

  it("503 AUTH_INDISPONIBLE deux fois : échec, jamais plus de deux appels", async () => {
    appelerApi.mockRejectedValue(new ErreurApi("AUTH_INDISPONIBLE", 503));
    expect(await supprimerCompte()).toEqual({ ok: false, raison: "echec" });
    expect(appelerApi).toHaveBeenCalledTimes(2);
  });

  it.each([
    [new ErreurApi("CONNEXION_EXPIREE", 401), "expiree"],
    [new ErreurApi("ADMIN_NON_SUPPRIMABLE", 409), "admin"],
    [new ErreurApi("COMPTE_DESACTIVE", 403), "echec"],
    [new ErreurApi("SERVICE_INDISPONIBLE", 503), "echec"],
    [new Error("réseau"), "echec"],
  ])("erreur %# : un seul appel, raison %s", async (erreur, raison) => {
    appelerApi.mockRejectedValue(erreur);
    expect(await supprimerCompte()).toEqual({ ok: false, raison });
    expect(appelerApi).toHaveBeenCalledTimes(1);
  });

  it("deux appels simultanés partagent la même requête", async () => {
    appelerApi.mockResolvedValue(undefined);
    const [a, b] = await Promise.all([supprimerCompte(), supprimerCompte()]);
    expect(a).toEqual(b);
    expect(appelerApi).toHaveBeenCalledTimes(1);
  });
});

describe("effacement des données locales", () => {
  it("vide le localStorage et les brouillons", () => {
    window.localStorage.setItem("ragsco:brouillon:s-1", "x");
    window.localStorage.setItem("ragsco:brouillon:accueil", "y");
    window.localStorage.setItem("sb-clef-auth-token", "jeton");
    effacerDonneesLocales();
    expect(window.localStorage.length).toBe(0);
  });

  it("un stockage indisponible ne casse rien (try/catch)", () => {
    vi.spyOn(Storage.prototype, "clear").mockImplementation(() => {
      throw new Error("indisponible");
    });
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => {
      throw new Error("indisponible");
    });
    expect(() => effacerDonneesLocales()).not.toThrow();
  });

  it("terminerSuppressionCompte : session locale révoquée, message posé, retour à la page de connexion, dans cet ordre", async () => {
    const ordre: string[] = [];
    purgerSessionLocale.mockImplementation(async () => void ordre.push("session"));
    aller.mockImplementation(() => void ordre.push("aller"));
    window.localStorage.setItem("a", "b");
    await terminerSuppressionCompte();
    expect(ordre).toEqual(["session", "aller"]);
    expect(window.localStorage.length).toBe(0);
    expect(aller).toHaveBeenCalledWith("/");
    expect(consommerMessageConnexion()).toBe("COMPTE_SUPPRIME");
    expect(consommerMessageConnexion()).toBeNull(); // consommé une seule fois
  });
});
