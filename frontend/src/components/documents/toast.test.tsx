import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Toast } from "./toast";

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const avancer = (ms: number) => act(() => void vi.advanceTimersByTime(ms));

describe("Toast", () => {
  it("disparaît à 4000 ms, pas à 3999", () => {
    render(<Toast message="Bonjour" identifiant={1} />);
    expect(screen.getByRole("status").textContent).toBe("Bonjour");
    avancer(3999);
    expect(screen.getByRole("status").textContent).toBe("Bonjour");
    avancer(1);
    expect(screen.getByRole("status").textContent).toBe("");
  });

  it("pause au survol puis disparition après la sortie", () => {
    render(<Toast message="Bonjour" identifiant={1} />);
    const message = screen.getByText("Bonjour");
    fireEvent.mouseEnter(message);
    avancer(10_000);
    expect(screen.queryByText("Bonjour")).not.toBeNull();
    fireEvent.mouseLeave(message);
    avancer(4000);
    expect(screen.queryByText("Bonjour")).toBeNull();
  });

  it("pause au focus puis disparition après la perte du focus", () => {
    render(<Toast message="Bonjour" identifiant={1} />);
    const message = screen.getByText("Bonjour");
    fireEvent.focus(message);
    avancer(10_000);
    expect(screen.queryByText("Bonjour")).not.toBeNull();
    fireEvent.blur(message);
    avancer(4000);
    expect(screen.queryByText("Bonjour")).toBeNull();
  });

  it("nouveau message : délai redémarré, et la pause du précédent ne persiste pas", () => {
    const { rerender } = render(<Toast message="Un" identifiant={1} />);
    avancer(3000);
    rerender(<Toast message="Deux" identifiant={2} />);
    avancer(3999);
    expect(screen.queryByText("Deux")).not.toBeNull();
    avancer(1);
    expect(screen.queryByText("Deux")).toBeNull();

    rerender(<Toast message="Trois" identifiant={3} />);
    fireEvent.mouseEnter(screen.getByText("Trois"));
    rerender(<Toast message="Quatre" identifiant={4} />);
    avancer(4000);
    expect(screen.queryByText("Quatre")).toBeNull();
  });
});
