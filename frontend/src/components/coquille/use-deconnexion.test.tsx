import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const deconnecter = vi.fn();
vi.mock("@/lib/auth/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/auth/session")>()),
  deconnecter: () => deconnecter(),
}));

import { useDeconnexion } from "./use-deconnexion";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("useDeconnexion", () => {
  it("double clic : un seul appel, occupé tant que la déconnexion dure", async () => {
    deconnecter.mockReturnValue(new Promise(() => {}));
    const { result } = renderHook(() => useDeconnexion());
    act(() => {
      result.current.lancer();
      result.current.lancer();
    });
    expect(deconnecter).toHaveBeenCalledTimes(1);
    expect(result.current.occupe).toBe(true);
  });

  it("échec : occupé repasse à faux et un nouveau clic est possible", async () => {
    deconnecter.mockRejectedValueOnce(new Error("réseau")).mockReturnValue(new Promise(() => {}));
    const { result } = renderHook(() => useDeconnexion());
    await act(async () => {
      result.current.lancer();
    });
    expect(result.current.occupe).toBe(false);
    await act(async () => {
      result.current.lancer();
    });
    expect(deconnecter).toHaveBeenCalledTimes(2);
    expect(result.current.occupe).toBe(true);
  });
});
