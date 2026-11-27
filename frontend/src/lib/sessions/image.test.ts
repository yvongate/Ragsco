import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DELAI_IMAGE_MS, definirFournisseurDeJeton } from "@/lib/api/client";

const refreshSession = vi.fn();
const signOut = vi.fn();
const aller = vi.fn();

vi.mock("@/lib/auth/supabase", () => ({ clientSupabase: () => ({ auth: { signOut, refreshSession } }) }));
vi.mock("@/lib/auth/navigation", () => ({ aller: (u: string) => aller(u) }));

import { lireImagePage } from "./image";

const SESSION = "00000000-0000-4000-8000-00000000000a";
const SOURCE = "00000000-0000-4000-8000-000000000301";
const fetchMock = vi.fn();

// Réponse factice : le `Blob` de jsdom n'est pas accepté par le `Response` de Node.
const webp = () =>
  ({
    ok: true,
    status: 200,
    headers: new Headers({ "content-type": "image/webp" }),
    blob: async () => new Blob(["RIFFxxxxWEBP"], { type: "image/webp" }),
  }) as unknown as Response;
const erreur = (status: number, code: string) =>
  new Response(JSON.stringify({ code }), { status, headers: { "content-type": "application/json" } });

beforeEach(() => {
  vi.stubEnv("NEXT_PUBLIC_API_URL", "http://api.test");
  vi.stubGlobal("fetch", fetchMock);
  fetchMock.mockReset();
  refreshSession.mockReset();
  signOut.mockResolvedValue({ error: null });
  let jeton = "jeton-1";
  definirFournisseurDeJeton(() => jeton);
  refreshSession.mockImplementation(async () => {
    jeton = "jeton-2";
    return { data: { session: {} }, error: null };
  });
  window.history.pushState({}, "", "/sessions/7");
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  definirFournisseurDeJeton(() => null);
  window.localStorage.clear();
  window.sessionStorage.clear();
});

describe("lireImagePage", () => {
  it("GET avec le jeton Bearer, sans cookie ni numéro de page ; renvoie un Blob", async () => {
    fetchMock.mockResolvedValue(webp());
    const signal = new AbortController().signal;
    const b = await lireImagePage(SESSION, SOURCE, signal);
    expect(b).toBeInstanceOf(Blob);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(`http://api.test/api/v1/sessions/${SESSION}/sources/${SOURCE}/image`);
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("omit");
    expect(init.headers.Authorization).toBe("Bearer jeton-1");
    expect(init.signal).toBeInstanceOf(AbortSignal); // relié à `signal` et à l'échéance
    expect(String(url)).not.toMatch(/\?|page/);
  });

  it("404 IMAGE_INTROUVABLE : ErreurApi, aucun rejeu", async () => {
    fetchMock.mockImplementation(async () => erreur(404, "IMAGE_INTROUVABLE"));
    await expect(lireImagePage(SESSION, SOURCE)).rejects.toMatchObject({ code: "IMAGE_INTROUVABLE", status: 404 });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("réseau en échec : SERVICE_INDISPONIBLE", async () => {
    fetchMock.mockRejectedValue(new TypeError("réseau"));
    await expect(lireImagePage(SESSION, SOURCE)).rejects.toMatchObject({ code: "SERVICE_INDISPONIBLE" });
  });

  it("corps qui n'est pas une image : REPONSE_INVALIDE", async () => {
    fetchMock.mockResolvedValue(new Response("<html>", { status: 200, headers: { "content-type": "text/html" } }));
    await expect(lireImagePage(SESSION, SOURCE)).rejects.toMatchObject({ code: "REPONSE_INVALIDE" });
  });

  it("annulation : l'erreur est celle de l'annulation", async () => {
    const c = new AbortController();
    c.abort();
    await expect(lireImagePage(SESSION, SOURCE, c.signal)).rejects.toBeDefined();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("401 CONNEXION_EXPIREE : jeton renouvelé une fois puis rejeu", async () => {
    fetchMock.mockImplementationOnce(async () => erreur(401, "CONNEXION_EXPIREE")).mockResolvedValueOnce(webp());
    await expect(lireImagePage(SESSION, SOURCE)).resolves.toBeInstanceOf(Blob);
    expect(refreshSession).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[1][1].headers.Authorization).toBe("Bearer jeton-2");
    expect(aller).not.toHaveBeenCalled();
  });

  it("fetch avec cache: no-store (compromis : Précédent/Suivant retélécharge l'image)", async () => {
    fetchMock.mockResolvedValue(webp());
    await lireImagePage(SESSION, SOURCE);
    expect(fetchMock.mock.calls[0][1].cache).toBe("no-store");
  });

  it.each([
    ["image/svg+xml", undefined],
    ["image/gif", undefined],
    ["text/html", undefined],
    ["image/webp", String(13 * 1024 * 1024)],
  ])("refuse %s (Content-Length %s) sans lire le corps", async (type, taille) => {
    const blobLu = vi.fn();
    fetchMock.mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({ "content-type": type, ...(taille ? { "content-length": taille } : {}) }),
      blob: blobLu,
    });
    await expect(lireImagePage(SESSION, SOURCE)).rejects.toMatchObject({ code: "REPONSE_INVALIDE" });
    expect(blobLu).not.toHaveBeenCalled();
  });

  it.each(["image/png", "image/jpeg", "image/webp; charset=binary"])("accepte %s", async (type) => {
    fetchMock.mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({ "content-type": type, "content-length": "1024" }),
      blob: async () => new Blob(["x"], { type: "image/webp" }),
    });
    await expect(lireImagePage(SESSION, SOURCE)).resolves.toBeInstanceOf(Blob);
  });

  it("échéance dépassée : erreur SERVICE_INDISPONIBLE (minuteurs factices)", async () => {
    vi.useFakeTimers();
    try {
      fetchMock.mockImplementation(
        (_u: string, init: RequestInit) =>
          new Promise((_resolve, reject) => {
            init.signal?.addEventListener("abort", () => reject(new DOMException("abort", "AbortError")));
          }),
      );
      const attente = lireImagePage(SESSION, SOURCE);
      const verdict = expect(attente).rejects.toMatchObject({ code: "SERVICE_INDISPONIBLE" });
      await vi.advanceTimersByTimeAsync(DELAI_IMAGE_MS + 10);
      await verdict;
    } finally {
      vi.useRealTimers();
    }
  });

  it("401 puis annulation : aucun renouvellement de jeton ni déconnexion", async () => {
    const c = new AbortController();
    fetchMock.mockImplementation(async () => {
      c.abort(); // l'utilisateur change de source pendant la réponse
      return erreur(401, "CONNEXION_EXPIREE");
    });
    await expect(lireImagePage(SESSION, SOURCE, c.signal)).rejects.toMatchObject({ code: "CONNEXION_EXPIREE" });
    expect(refreshSession).not.toHaveBeenCalled();
    expect(aller).not.toHaveBeenCalled();
    expect(signOut).not.toHaveBeenCalled();
  });

  it("annulation pendant le renouvellement : pas de rejeu ni de déconnexion", async () => {
    const c = new AbortController();
    fetchMock.mockImplementation(async () => erreur(401, "CONNEXION_EXPIREE"));
    refreshSession.mockImplementation(async () => {
      c.abort();
      return { data: { session: {} }, error: null };
    });
    await expect(lireImagePage(SESSION, SOURCE, c.signal)).rejects.toMatchObject({ code: "CONNEXION_EXPIREE" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(aller).not.toHaveBeenCalled();
  });

  it("deux images en 401 simultanés : un seul renouvellement, une seule déconnexion", async () => {
    refreshSession.mockImplementation(async () => ({ data: { session: null }, error: { message: "refus" } }));
    fetchMock.mockImplementation(async () => erreur(401, "CONNEXION_EXPIREE"));
    const resultats = await Promise.allSettled([lireImagePage(SESSION, SOURCE), lireImagePage(SESSION, SOURCE)]);
    expect(resultats.every((r) => r.status === "rejected")).toBe(true);
    expect(refreshSession).toHaveBeenCalledTimes(1);
    expect(signOut).toHaveBeenCalledTimes(1);
    expect(aller).toHaveBeenCalledTimes(1);
  });

  it("401 persistant : écran de connexion expirée et erreur remontée", async () => {
    fetchMock.mockImplementation(async () => erreur(401, "CONNEXION_EXPIREE"));
    await expect(lireImagePage(SESSION, SOURCE)).rejects.toMatchObject({ code: "CONNEXION_EXPIREE" });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(aller).toHaveBeenCalledWith("/connexion-expiree");
  });
});
