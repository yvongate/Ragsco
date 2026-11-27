import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  definirFournisseurDeJeton,
  ErreurApi,
  lireEtatAttente,
  relancerRequetes,
  requete,
  verifierSante,
} from "./client";

function reponseJson(status: number, corps?: unknown): Response {
  return new Response(corps === undefined ? null : JSON.stringify(corps), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** Réponse livrée après `ms` millisecondes (horloge simulée). */
function apres(ms: number, reponse: Response): Promise<Response> {
  return new Promise((resolve) => setTimeout(() => resolve(reponse), ms));
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubEnv("NEXT_PUBLIC_API_URL", "http://api.test");
  definirFournisseurDeJeton(() => null);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("délai de 8 s", () => {
  it("n'affiche pas le bandeau pour une réponse à 7,9 s", async () => {
    vi.stubGlobal("fetch", vi.fn(() => apres(7_900, reponseJson(200, { ok: true }))));
    const p = requete("/api/v1/me");
    await vi.advanceTimersByTimeAsync(7_899);
    expect(lireEtatAttente()).toBe("repos");
    await vi.advanceTimersByTimeAsync(1);
    await expect(p).resolves.toEqual({ ok: true });
    expect(lireEtatAttente()).toBe("repos");
  });

  it("affiche le bandeau à 8,1 s puis le retire dès la réponse", async () => {
    vi.stubGlobal("fetch", vi.fn(() => apres(8_100, reponseJson(200, { ok: true }))));
    const p = requete("/api/v1/me");
    await vi.advanceTimersByTimeAsync(8_001);
    expect(lireEtatAttente()).toBe("reveil");
    await vi.advanceTimersByTimeAsync(100);
    await expect(p).resolves.toEqual({ ok: true });
    expect(lireEtatAttente()).toBe("repos");
  });
});

describe("rejeu", () => {
  it("rejoue un GET toutes les 3 s pendant 90 s puis signale l'indisponibilité", async () => {
    const fetchMock = vi.fn(() => Promise.reject(new TypeError("réseau")));
    vi.stubGlobal("fetch", fetchMock);
    const annulation = new AbortController();
    const p = requete("/api/v1/me", { signal: annulation.signal });
    p.catch(() => {});
    await vi.advanceTimersByTimeAsync(2_999);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(9_000);
    expect(lireEtatAttente()).toBe("reveil");
    await vi.advanceTimersByTimeAsync(78_000);
    expect(fetchMock).toHaveBeenCalledTimes(31);
    expect(lireEtatAttente()).toBe("indisponible");
    annulation.abort();
    await vi.advanceTimersByTimeAsync(0);
    expect(lireEtatAttente()).toBe("repos");
  });

  it("rejoue sur 503 puis traite la réponse normalement", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(reponseJson(503, { code: "SERVICE_INDISPONIBLE", message: "x" }))
      .mockResolvedValueOnce(reponseJson(200, { vivant: true }));
    vi.stubGlobal("fetch", fetchMock);
    const p = requete("/health");
    await vi.advanceTimersByTimeAsync(3_000);
    await expect(p).resolves.toEqual({ vivant: true });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("rejoue POST /api/v1/me et PATCH", async () => {
    for (const [methode, chemin] of [
      ["POST", "/api/v1/me"],
      ["PATCH", "/api/v1/me"],
    ] as const) {
      const fetchMock = vi
        .fn()
        .mockRejectedValueOnce(new TypeError("réseau"))
        .mockResolvedValueOnce(reponseJson(200, {}));
      vi.stubGlobal("fetch", fetchMock);
      const p = requete(chemin, { method: methode, body: {} });
      await vi.advanceTimersByTimeAsync(3_000);
      await expect(p).resolves.toEqual({});
      expect(fetchMock).toHaveBeenCalledTimes(2);
    }
  });

  it("ne rejoue jamais un autre POST ni un DELETE", async () => {
    for (const [methode, chemin] of [
      ["POST", "/api/v1/questions"],
      ["DELETE", "/api/v1/sessions/1"],
    ] as const) {
      const fetchMock = vi.fn(() => Promise.reject(new TypeError("réseau")));
      vi.stubGlobal("fetch", fetchMock);
      const p = requete(chemin, { method: methode });
      const attendu = expect(p).rejects.toMatchObject({ code: "SERVICE_INDISPONIBLE" });
      await vi.advanceTimersByTimeAsync(10_000);
      await attendu;
      expect(fetchMock).toHaveBeenCalledTimes(1);
    }
  });

  it("relance la requête au clic sur Réessayer après 90 s", async () => {
    const fetchMock = vi.fn(() => Promise.resolve(reponseJson(503, { code: "AUTH_INDISPONIBLE", message: "x" })));
    vi.stubGlobal("fetch", fetchMock);
    const p = requete("/api/v1/me");
    await vi.advanceTimersByTimeAsync(90_000);
    expect(lireEtatAttente()).toBe("indisponible");
    const appels = fetchMock.mock.calls.length;
    fetchMock.mockImplementation(() => Promise.resolve(reponseJson(200, { ok: 1 })));
    relancerRequetes();
    await expect(p).resolves.toEqual({ ok: 1 });
    expect(fetchMock.mock.calls.length).toBe(appels + 1);
    expect(lireEtatAttente()).toBe("repos");
  });
});

describe("erreurs typées", () => {
  it("lève une ErreurApi portant code et retry_after, sans reprendre le message", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(reponseJson(429, { code: "RATE_LIMITED", message: "texte serveur", retry_after: 12 }))),
    );
    const erreur = await requete("/api/v1/questions", { method: "POST" }).catch((e: unknown) => e);
    expect(erreur).toBeInstanceOf(ErreurApi);
    expect(erreur).toMatchObject({ code: "RATE_LIMITED", retryAfter: 12, status: 429 });
    expect((erreur as ErreurApi).message).not.toContain("texte serveur");
    expect(lireEtatAttente()).toBe("repos");
  });

  it("remonte AUTH_INDISPONIBLE sans accorder d'accès sur un POST", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(reponseJson(503, { code: "AUTH_INDISPONIBLE", message: "x" }))),
    );
    await expect(requete("/api/v1/questions", { method: "POST" })).rejects.toMatchObject({
      code: "AUTH_INDISPONIBLE",
      status: 503,
    });
  });
});

describe("en-têtes", () => {
  it("envoie Authorization: Bearer quand un jeton existe, sans cookie", async () => {
    definirFournisseurDeJeton(() => "jeton-abc");
    const fetchMock = vi.fn<typeof fetch>(() => Promise.resolve(reponseJson(200, {})));
    vi.stubGlobal("fetch", fetchMock);
    await requete("/api/v1/me");
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("http://api.test/api/v1/me");
    expect((init?.headers as Record<string, string>).Authorization).toBe("Bearer jeton-abc");
    expect(init?.credentials).toBe("omit");
  });

  it("n'envoie aucun en-tête Authorization sans session", async () => {
    const fetchMock = vi.fn<typeof fetch>(() => Promise.resolve(reponseJson(200, {})));
    vi.stubGlobal("fetch", fetchMock);
    await requete("/api/v1/me");
    const [, init] = fetchMock.mock.calls[0];
    expect(init?.headers as Record<string, string>).not.toHaveProperty("Authorization");
    expect(init?.credentials).toBe("omit");
  });
});

describe("GET /health en arrière-plan", () => {
  it("échoue en silence après 90 s, sans état d'indisponibilité", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("réseau"))));
    const p = verifierSante();
    const attendu = expect(p).rejects.toMatchObject({ code: "SERVICE_INDISPONIBLE" });
    await vi.advanceTimersByTimeAsync(90_000);
    await attendu;
    expect(lireEtatAttente()).toBe("repos");
  });
});

describe("statuts et codes d'indisponibilité", () => {
  it("rejoue un GET sur 502 et 504", async () => {
    for (const statut of [502, 504]) {
      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce(new Response(null, { status: statut }))
        .mockResolvedValueOnce(reponseJson(200, { ok: 1 }));
      vi.stubGlobal("fetch", fetchMock);
      const p = requete("/health");
      await vi.advanceTimersByTimeAsync(3_000);
      await expect(p).resolves.toEqual({ ok: 1 });
      expect(fetchMock).toHaveBeenCalledTimes(2);
    }
  });

  it("rejoue sur le code SERVICE_INDISPONIBLE ou AUTH_INDISPONIBLE quel que soit le statut", async () => {
    for (const code of ["SERVICE_INDISPONIBLE", "AUTH_INDISPONIBLE"]) {
      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce(reponseJson(500, { code, message: "x" }))
        .mockResolvedValueOnce(reponseJson(200, { ok: 1 }));
      vi.stubGlobal("fetch", fetchMock);
      const p = requete("/api/v1/me");
      await vi.advanceTimersByTimeAsync(3_000);
      await expect(p).resolves.toEqual({ ok: 1 });
    }
  });

  it("ne rejoue pas une erreur applicative 4xx", async () => {
    const fetchMock = vi.fn(() => Promise.resolve(reponseJson(403, { code: "ACCES_REFUSE", message: "x" })));
    vi.stubGlobal("fetch", fetchMock);
    await expect(requete("/api/v1/me")).rejects.toMatchObject({ code: "ACCES_REFUSE" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe("annulation", () => {
  it("lève la raison si le signal est déjà annulé, sans appeler fetch", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const annulation = new AbortController();
    annulation.abort(new Error("annulé"));
    await expect(requete("/health", { signal: annulation.signal })).rejects.toThrow("annulé");
    expect(fetchMock).not.toHaveBeenCalled();
    expect(lireEtatAttente()).toBe("repos");
  });

  it("annulation pendant l'attente indisponible : la requête se termine", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("réseau"))));
    const annulation = new AbortController();
    const p = requete("/api/v1/me", { signal: annulation.signal });
    const attendu = expect(p).rejects.toThrow("stop");
    await vi.advanceTimersByTimeAsync(90_000);
    expect(lireEtatAttente()).toBe("indisponible");
    annulation.abort(new Error("stop"));
    await attendu;
    expect(lireEtatAttente()).toBe("repos");
  });

  it("après Réessayer, l'annulation tardive n'affecte plus l'attente", async () => {
    const fetchMock = vi.fn<typeof fetch>(() => Promise.reject(new TypeError("réseau")));
    vi.stubGlobal("fetch", fetchMock);
    const annulation = new AbortController();
    const p = requete("/api/v1/me", { signal: annulation.signal });
    p.catch(() => {});
    await vi.advanceTimersByTimeAsync(90_000);
    fetchMock.mockImplementation(() => Promise.resolve(reponseJson(200, { ok: 1 })));
    relancerRequetes();
    await expect(p).resolves.toEqual({ ok: 1 });
    annulation.abort();
  });
});

describe("réponses 2xx", () => {
  it("renvoie undefined pour un 204", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(null, { status: 204 }))));
    await expect(requete("/api/v1/me", { method: "PATCH" })).resolves.toBeUndefined();
  });

  it("lève REPONSE_INVALIDE si le JSON est illisible", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response("pas du json", { status: 200 }))));
    await expect(requete("/health")).rejects.toMatchObject({ code: "REPONSE_INVALIDE" });
  });
});

describe("jeton relu à chaque tentative", () => {
  it("reconstruit Authorization à chaque rejeu", async () => {
    let n = 0;
    definirFournisseurDeJeton(() => `jeton-${++n}`);
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockRejectedValueOnce(new TypeError("réseau"))
      .mockResolvedValueOnce(reponseJson(200, {}));
    vi.stubGlobal("fetch", fetchMock);
    const p = requete("/api/v1/me");
    await vi.advanceTimersByTimeAsync(3_000);
    await p;
    const auth = fetchMock.mock.calls.map((c) => (c[1]?.headers as Record<string, string>).Authorization);
    expect(auth).toEqual(["Bearer jeton-1", "Bearer jeton-2"]);
  });

  it("envoie la requête sans en-tête si le fournisseur échoue", async () => {
    definirFournisseurDeJeton(() => {
      throw new Error("boum");
    });
    const fetchMock = vi.fn<typeof fetch>(() => Promise.resolve(reponseJson(200, {})));
    vi.stubGlobal("fetch", fetchMock);
    await requete("/api/v1/me");
    expect(fetchMock.mock.calls[0][1]?.headers as Record<string, string>).not.toHaveProperty("Authorization");
  });
});

describe("configuration", () => {
  it("lève CONFIG_API_MANQUANTE si NEXT_PUBLIC_API_URL est absente", async () => {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "");
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    await expect(requete("/health")).rejects.toMatchObject({ code: "CONFIG_API_MANQUANTE" });
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe("priorité de l'état indisponible", () => {
  it("garde indisponible même si une autre requête est en réveil", async () => {
    const fetchMock = vi.fn<typeof fetch>((url) =>
      String(url).endsWith("/lent") ? new Promise<Response>(() => {}) : Promise.reject(new TypeError("réseau")),
    );
    vi.stubGlobal("fetch", fetchMock);
    const a1 = new AbortController();
    const a2 = new AbortController();
    const p1 = requete("/api/v1/me", { signal: a1.signal });
    const p2 = requete("/lent", { signal: a2.signal });
    p1.catch(() => {});
    p2.catch(() => {});
    await vi.advanceTimersByTimeAsync(89_000);
    expect(lireEtatAttente()).toBe("reveil");
    await vi.advanceTimersByTimeAsync(1_000);
    expect(lireEtatAttente()).toBe("indisponible");
    a1.abort();
    a2.abort();
  });
});

describe("sansRejeu", () => {
  it("503 : un seul fetch et rejet immédiat (pas de rejeu)", async () => {
    const fetchMock = vi.fn(() => Promise.resolve(reponseJson(503, { code: "SERVICE_INDISPONIBLE" })));
    vi.stubGlobal("fetch", fetchMock);
    await expect(requete("/api/v1/admin/documents", { sansRejeu: true })).rejects.toMatchObject({
      code: "SERVICE_INDISPONIBLE",
      status: 503,
    });
    await vi.advanceTimersByTimeAsync(10_000);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("panne réseau : un seul fetch et rejet immédiat", async () => {
    const fetchMock = vi.fn(() => Promise.reject(new TypeError("réseau")));
    vi.stubGlobal("fetch", fetchMock);
    await expect(requete("/api/v1/admin/documents", { sansRejeu: true })).rejects.toBeInstanceOf(ErreurApi);
    await vi.advanceTimersByTimeAsync(10_000);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
