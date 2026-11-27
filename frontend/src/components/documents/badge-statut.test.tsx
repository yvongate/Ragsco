import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { BadgeStatut } from "./badge-statut";

afterEach(cleanup);

describe("BadgeStatut", () => {
  it.each([
    ["en_attente", "En attente", "lucide-clock"],
    ["en_cours", "En cours", "lucide-loader"],
    ["termine", "Terminé", "lucide-check"],
    ["echec", "Échec", "lucide-circle-x"],
  ] as const)("%s : icône ET libellé", (statut, libelle, icone) => {
    const { container } = render(<BadgeStatut statut={statut} />);
    expect(screen.getByText(libelle)).toBeTruthy();
    const svg = container.querySelector("svg");
    expect(svg).not.toBeNull();
    expect(svg?.getAttribute("aria-hidden")).toBe("true");
    expect(svg?.getAttribute("class")).toContain(icone);
  });

  it("fond neutre, teinte seulement sur le texte et l'icône", () => {
    render(<BadgeStatut statut="termine" />);
    const badge = screen.getByText("Terminé");
    expect(badge.className).toContain("bg-surface");
    expect(badge.className).toContain("text-success");
    render(<BadgeStatut statut="echec" />);
    expect(screen.getByText("Échec").className).toContain("text-danger");
  });
});
