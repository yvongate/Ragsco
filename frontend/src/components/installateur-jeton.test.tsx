import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/auth/supabase", async () => ({
  jetonCourant: async () => "jeton-simule",
}));

import { definirFournisseurDeJeton, requete } from "@/lib/api/client";
import { InstallateurJeton } from "./installateur-jeton";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  definirFournisseurDeJeton(() => null);
});

describe("InstallateurJeton", () => {
  it("le client d'API envoie le jeton Supabase en Authorization: Bearer", async () => {
    const fetchMock = vi.fn(async () => new Response("{}", { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    render(<InstallateurJeton />);
    await requete("/api/v1/me");
    const init = (fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1];
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer jeton-simule");
    expect(init.credentials).toBe("omit");
  });
});
