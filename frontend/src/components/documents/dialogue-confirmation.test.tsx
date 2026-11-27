import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createRef, useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DialogueConfirmation } from "./dialogue-confirmation";

afterEach(cleanup);

function Hote({ occupe = false, surConfirmer = () => {} }: { occupe?: boolean; surConfirmer?: () => void }) {
  const [ouvert, setOuvert] = useState(false);
  const ref = createRef<HTMLButtonElement>();
  return (
    <>
      <button ref={ref} onClick={() => setOuvert(true)}>
        Ouvrir
      </button>
      {ouvert && (
        <DialogueConfirmation
          titre="Titre"
          texte="Texte du dialogue"
          libelleAction="Valider"
          destructive
          occupe={occupe}
          erreur="Une erreur"
          declencheur={ref}
          surConfirmer={surConfirmer}
          surAnnuler={() => setOuvert(false)}
        />
      )}
    </>
  );
}

describe("DialogueConfirmation", () => {
  it("rôle alertdialog nommé et décrit, focus initial sur « Annuler », action à droite", () => {
    render(<Hote />);
    fireEvent.click(screen.getByText("Ouvrir"));
    const d = screen.getByRole("alertdialog", { name: "Titre" });
    expect(d.getAttribute("aria-modal")).toBe("true");
    expect(document.getElementById(d.getAttribute("aria-describedby") as string)?.textContent).toBe("Texte du dialogue");
    const boutons = d.querySelectorAll("button");
    expect(boutons[0].textContent).toBe("Annuler");
    expect(boutons[1].textContent).toBe("Valider");
    expect(boutons[1].className).toContain("bg-danger");
    expect(document.activeElement).toBe(boutons[0]);
    expect(screen.getByRole("alert").textContent).toBe("Une erreur");
  });

  it("Échap ferme et rend le focus au déclencheur", () => {
    render(<Hote />);
    const ouvrir = screen.getByText("Ouvrir");
    fireEvent.click(ouvrir);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(ouvrir);
  });

  it("Tab et Maj+Tab bouclent dans le dialogue", () => {
    render(<Hote />);
    fireEvent.click(screen.getByText("Ouvrir"));
    const [annuler, valider] = Array.from(screen.getByRole("alertdialog").querySelectorAll("button"));
    valider.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toBe(annuler);
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(valider);
  });

  it("l'action appelle surConfirmer ; occupé : boutons désactivés et Échap sans effet", () => {
    const surConfirmer = vi.fn();
    const { unmount } = render(<Hote surConfirmer={surConfirmer} />);
    fireEvent.click(screen.getByText("Ouvrir"));
    fireEvent.click(screen.getByText("Valider"));
    expect(surConfirmer).toHaveBeenCalledTimes(1);
    unmount();

    render(<Hote occupe />);
    fireEvent.click(screen.getByText("Ouvrir"));
    const valider = screen.getByText("Valider");
    expect(valider.getAttribute("aria-busy")).toBe("true");
    expect(valider.getAttribute("aria-disabled")).toBe("true");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.getByRole("alertdialog")).toBeTruthy();
  });
});

describe("DialogueConfirmation : portail", () => {
  it("est monté sous document.body, pas dans le conteneur de rendu", () => {
    const { container } = render(<Hote />);
    fireEvent.click(screen.getByText("Ouvrir"));
    const d = screen.getByRole("alertdialog");
    expect(container.contains(d)).toBe(false);
    expect(d.parentElement?.parentElement).toBe(document.body);
  });
});
