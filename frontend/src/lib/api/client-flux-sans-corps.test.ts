import { afterEach, describe, expect, it, vi } from "vitest";
import { ouvrirFlux } from "./client";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("ouvrirFlux sans corps (régénération)", () => {
  async function appel(body: unknown) {
    vi.stubEnv("NEXT_PUBLIC_API_URL", "http://api.test");
    const fetchMock = vi.fn().mockResolvedValue(new Response(new ReadableStream(), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await ouvrirFlux("/x", { body });
    return fetchMock.mock.calls[0][1] as RequestInit & { headers: Record<string, string> };
  }

  it("n'envoie ni Content-Type ni corps quand il n'y a pas de corps", async () => {
    const init = await appel(undefined);
    expect(init.method).toBe("POST");
    expect(init.body).toBeUndefined();
    expect(init.headers["Content-Type"]).toBeUndefined();
    expect(init.headers.Accept).toBe("text/event-stream");
  });

  it("envoie le JSON et son Content-Type quand il y a un corps", async () => {
    const init = await appel({ a: 1 });
    expect(init.body).toBe('{"a":1}');
    expect(init.headers["Content-Type"]).toBe("application/json");
  });
});
