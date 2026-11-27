import { beforeEach, describe, expect, it, vi } from "vitest";

const appelerApi = vi.fn();
vi.mock("@/lib/auth/session", () => ({ appelerApi: (...a: unknown[]) => appelerApi(...a) }));

import { lireStatistiques, lireTableauDeBord } from "./api";

beforeEach(() => appelerApi.mockReset().mockResolvedValue({}));

describe("client du tableau de bord et des statistiques", () => {
  it("tableau de bord : une lecture avec la série de 30 jours, annulable", async () => {
    const signal = new AbortController().signal;
    await lireTableauDeBord(signal);
    expect(appelerApi).toHaveBeenCalledWith("/api/v1/admin/tableau-de-bord?periode=30", { signal });
  });

  it("statistiques : la période est envoyée (7 ou 30), aucune autre donnée", async () => {
    await lireStatistiques(7);
    await lireStatistiques(30);
    expect(appelerApi.mock.calls.map((c) => c[0])).toEqual([
      "/api/v1/admin/statistiques?periode=7",
      "/api/v1/admin/statistiques?periode=30",
    ]);
  });
});
