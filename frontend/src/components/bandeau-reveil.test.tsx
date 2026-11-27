import { readFileSync } from "node:fs";
import { join } from "node:path";
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { requete } from "@/lib/api/client";
import { BandeauReveil } from "./bandeau-reveil";
import { ReveilServeur } from "./reveil-serveur";

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("BandeauReveil", () => {
  it("rend une région role=status vide au repos", () => {
    render(<BandeauReveil />);
    expect(screen.getByRole("status").textContent).toBe("");
  });

  it("affiche un bandeau role=status sans le mot erreur ni panne, puis disparaît", async () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise((resolve) => setTimeout(() => resolve(new Response("{}", { status: 200 })), 8_500))));
    render(<BandeauReveil />);
    const p = requete("/api/v1/me");
    await act(() => vi.advanceTimersByTimeAsync(8_100));

    const bandeau = screen.getByRole("status");
    expect(bandeau.textContent).toContain("Réveil du serveur…");
    expect(bandeau.textContent).toContain("Cela peut prendre une minute.");
    expect(bandeau.textContent?.toLowerCase()).not.toMatch(/erreur|panne/);
    expect(bandeau.querySelector("svg")?.getAttribute("class")).toContain("pulse-lent");

    await act(() => vi.advanceTimersByTimeAsync(500));
    await p;
    expect(screen.getByRole("status").textContent).toBe("");
  });

  it("affiche l'indisponibilité avec Réessayer après 90 s, et relance la requête", async () => {
    const fetchMock = vi.fn<() => Promise<Response>>(() => Promise.reject(new TypeError("réseau")));
    vi.stubGlobal("fetch", fetchMock);
    render(<BandeauReveil />);
    const p = requete("/api/v1/me");
    await act(() => vi.advanceTimersByTimeAsync(90_000));

    const bandeau = screen.getByRole("status");
    expect(bandeau.textContent).toContain("Le service est momentanément indisponible. Réessayez dans un instant.");
    expect(bandeau.textContent?.toLowerCase()).not.toMatch(/erreur|panne/);
    const avant = fetchMock.mock.calls.length;
    fetchMock.mockImplementation(() => Promise.resolve(new Response("{}", { status: 200 })));
    await act(async () => {
      screen.getByRole("button", { name: "Réessayer" }).click();
    });
    await act(() => vi.advanceTimersByTimeAsync(0));
    await expect(p).resolves.toEqual({});
    expect(fetchMock.mock.calls.length).toBe(avant + 1);
    expect(screen.getByRole("status").textContent).toBe("");
  });

  it("n'applique la pulsation que hors mouvement réduit (CSS)", () => {
    const css = readFileSync(join(import.meta.dirname, "..", "app", "globals.css"), "utf8");
    const bloc = css.slice(css.indexOf("@utility pulse-lent"));
    expect(bloc).toMatch(/prefers-reduced-motion: reduce\)\s*\{\s*animation: none;/);
  });
});

describe("ReveilServeur", () => {
  it("annule l'appel au démontage", async () => {
    let signal: AbortSignal | null | undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>((_u, init) => {
        signal = init?.signal;
        return new Promise<Response>(() => {});
      }),
    );
    const { unmount } = render(<ReveilServeur />);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(signal?.aborted).toBe(false);
    unmount();
    expect(signal?.aborted).toBe(true);
  });

  it("lance GET /health au montage sans rien afficher, même en cas d'échec", async () => {
    const fetchMock = vi.fn(() => Promise.resolve(new Response(null, { status: 400 })));
    vi.stubGlobal("fetch", fetchMock);
    const { container } = render(<ReveilServeur />);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String((fetchMock.mock.calls[0] as unknown[])[0])).toContain("/health");
    expect(container.innerHTML).toBe("");
  });
});
