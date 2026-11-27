import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi } from "@/lib/api/client";

// Story 3.13b : `appelerFlux` et le renouvellement du jeton (annulation, rejeu sans redirection).

const signOut = vi.fn();
const refreshSession = vi.fn();
const ouvrirFlux = vi.fn();
const aller = vi.fn();

vi.mock("./supabase", () => ({
  clientSupabase: () => ({ auth: { signOut, refreshSession } }),
}));
vi.mock("./navigation", () => ({ aller: (u: string) => aller(u) }));
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  ouvrirFlux: (...args: unknown[]) => ouvrirFlux(...args),
}));

import { appelerFlux } from "./session";

const EXPIRE = () => new ErreurApi("CONNEXION_EXPIREE", 401);

beforeEach(() => {
  signOut.mockResolvedValue({ error: null });
  refreshSession.mockResolvedValue({ data: { session: null }, error: new Error("refus") });
  window.history.pushState({}, "", "/session/7");
});
afterEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  vi.clearAllMocks();
});

describe("appelerFlux et la connexion expirée", () => {
  it("401 sans option : renouvellement refusé, écran de connexion expirée (comportement historique)", async () => {
    ouvrirFlux.mockRejectedValue(EXPIRE());
    await expect(appelerFlux("/x", { body: {} })).rejects.toMatchObject({ code: "CONNEXION_EXPIREE" });
    expect(aller).toHaveBeenCalledWith("/connexion-expiree");
  });

  it("`sansEcran` (rejeu d'une question affichée) : l'erreur est remontée, aucune redirection silencieuse", async () => {
    ouvrirFlux.mockRejectedValue(EXPIRE());
    await expect(appelerFlux("/x", { body: {} }, { sansEcran: true })).rejects.toMatchObject({ code: "CONNEXION_EXPIREE" });
    expect(aller).not.toHaveBeenCalled();
    expect(signOut).not.toHaveBeenCalled();
  });

  it("une demande annulée ne déclenche jamais l'écran de connexion expirée ni le renouvellement", async () => {
    const c = new AbortController();
    ouvrirFlux.mockImplementation(() => {
      c.abort();
      return Promise.reject(EXPIRE());
    });
    await expect(appelerFlux("/x", { body: {}, signal: c.signal })).rejects.toBeInstanceOf(ErreurApi);
    expect(refreshSession).not.toHaveBeenCalled();
    expect(aller).not.toHaveBeenCalled();
    expect(signOut).not.toHaveBeenCalled();
  });
});
