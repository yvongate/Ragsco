import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

// `AccueilConnecte` (story 3.5) utilise le routeur de Next : simulé hors application.
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
import { memoriserProfil, purgerProfil, type Profil } from "@/lib/auth/session";
import Accueil from "./page";

const PROFIL: Profil = {
  id: "00000000-0000-0000-0000-000000000001",
  email: "a@example.com",
  nom: null,
  actif: true,
  role: "etudiant",
  mode_affichage: "systeme",
  information_vue: false,
};
const TEXTE = "Les réponses sont générées par une IA et peuvent contenir des erreurs.";

afterEach(() => {
  cleanup();
  purgerProfil();
});

describe("page /accueil", () => {
  it("Étudiant sans information vue : encadré, bouton et titre", () => {
    memoriserProfil(PROFIL);
    render(<Accueil />);
    expect(screen.getByText(TEXTE)).toBeTruthy();
    expect(screen.getByRole("button", { name: "J'ai compris" })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 1 })).toBeTruthy();
  });

  it("monte l'Accueil : salutation, titre et compositeur, sans suggestion", () => {
    memoriserProfil({ ...PROFIL, nom: "Marie Dupont", information_vue: true });
    render(<Accueil />);
    expect(screen.getByText("Bonjour Marie")).toBeTruthy();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Que souhaitez-vous apprendre aujourd'hui ?",
    );
    expect(screen.getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual(["Envoyer la question"]);
    expect(screen.getByRole("textbox", { name: "Votre question" })).toBeTruthy();
  });

  it("information déjà vue : titre seul", () => {
    memoriserProfil({ ...PROFIL, information_vue: true });
    render(<Accueil />);
    expect(screen.queryByText(TEXTE)).toBeNull();
    expect(screen.getByRole("heading", { level: 1 })).toBeTruthy();
  });

  it("Administrateur : titre seul", () => {
    memoriserProfil({ ...PROFIL, role: "administrateur" });
    render(<Accueil />);
    expect(screen.queryByText(TEXTE)).toBeNull();
    expect(screen.getByRole("heading", { level: 1 })).toBeTruthy();
  });
});
