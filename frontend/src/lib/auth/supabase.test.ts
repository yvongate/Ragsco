import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const createBrowserClient = vi.fn();
vi.mock("@supabase/ssr", () => ({ createBrowserClient: (...a: unknown[]) => createBrowserClient(...a) }));

beforeEach(() => {
  vi.resetModules();
  createBrowserClient.mockReset();
});
afterEach(() => vi.unstubAllEnvs());

describe("clientSupabase", () => {
  it("lève une erreur claire si une variable manque", async () => {
    vi.stubEnv("NEXT_PUBLIC_SUPABASE_URL", "");
    const { clientSupabase } = await import("./supabase");
    expect(() => clientSupabase()).toThrow(/NEXT_PUBLIC_SUPABASE_URL/);
    vi.stubEnv("NEXT_PUBLIC_SUPABASE_URL", "http://supabase.test");
    vi.stubEnv("NEXT_PUBLIC_SUPABASE_ANON_KEY", "");
    expect(() => clientSupabase()).toThrow(/NEXT_PUBLIC_SUPABASE_ANON_KEY/);
    expect(createBrowserClient).not.toHaveBeenCalled();
  });

  it("crée une seule instance PKCE sans détection d'URL", async () => {
    createBrowserClient.mockReturnValue({ auth: {} });
    const { clientSupabase } = await import("./supabase");
    const a = clientSupabase();
    const b = clientSupabase();
    expect(a).toBe(b);
    expect(createBrowserClient).toHaveBeenCalledTimes(1);
    expect(createBrowserClient.mock.calls[0][2]).toMatchObject({
      auth: { flowType: "pkce", detectSessionInUrl: false },
    });
  });

  it("jetonCourant renvoie le jeton ou null", async () => {
    const getSession = vi.fn();
    createBrowserClient.mockReturnValue({ auth: { getSession } });
    const { jetonCourant } = await import("./supabase");
    getSession.mockResolvedValueOnce({ data: { session: { access_token: "jeton-test" } } });
    expect(await jetonCourant()).toBe("jeton-test");
    getSession.mockResolvedValueOnce({ data: { session: null } });
    expect(await jetonCourant()).toBeNull();
  });
});
