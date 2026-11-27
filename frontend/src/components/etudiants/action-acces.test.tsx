import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi } from "@/lib/api/client";
import { reinitialiserCouches } from "@/lib/couches";

const listerEtudiants = vi.fn();
const changerAcces = vi.fn();
vi.mock("@/lib/etudiants/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/etudiants/api")>()),
  listerEtudiants: (...a: unknown[]) => listerEtudiants(...a),
  changerAcces: (...a: unknown[]) => changerAcces(...a),
}));

import { PageEtudiants } from "./page-etudiants";

const ID = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
function compte(n: number, extra: Record<string, unknown> = {}) {
  return {
    id: ID(n),
    email: `etudiant${n}@ecole.fr`,
    nom: null,
    actif: true,
    derniere_connexion: "2020-03-04T10:00:00Z",
    nb_questions: 4,
    est_administrateur: false,
    ...extra,
  };
}
const admin = compte(0, { email: "prof@ecole.fr", est_administrateur: true, nb_questions: 0 });
const page = (items: unknown[]) => ({ items, next_cursor: null });

beforeEach(() => {
  listerEtudiants.mockReset();
  changerAcces.mockReset();
  reinitialiserCouches();
});
afterEach(cleanup);

const interrupteur = (n: number | "admin") =>
  screen.getByRole("switch", { name: `Accès du compte ${n === "admin" ? "prof@ecole.fr" : `etudiant${n}@ecole.fr`}` });

async function afficher(items: unknown[]) {
  listerEtudiants.mockResolvedValue(page(items));
  render(<PageEtudiants />);
  await screen.findByRole("table", { name: "Liste des étudiants" });
}

describe("interrupteur d'accès", () => {
  it("role switch, nom accessible, état lu dans aria-checked ET dans le badge, cible de 44 px", async () => {
    await afficher([admin, compte(1), compte(2, { actif: false })]);
    expect(interrupteur(1).getAttribute("aria-checked")).toBe("true");
    expect(interrupteur(2).getAttribute("aria-checked")).toBe("false");
    expect(interrupteur(1).className).toContain("size-touch");
    const [, ligne1, ligne2] = screen.getAllByTestId("ligne-etudiant");
    expect(within(ligne1).getByText("Actif")).toBeTruthy();
    expect(within(ligne2).getByText("Désactivé")).toBeTruthy();
  });

  it("ligne de l'Administrateur : désactivé (aria-disabled), texte visible, infobulle accessible, aucun dialogue", async () => {
    await afficher([admin, compte(1)]);
    const bascule = interrupteur("admin");
    expect(bascule.getAttribute("aria-disabled")).toBe("true");
    expect(bascule.getAttribute("aria-checked")).toBe("true");
    expect(bascule.getAttribute("title")).toBe("Le compte administrateur ne peut pas être désactivé.");
    const ligne = screen.getAllByTestId("ligne-etudiant")[0];
    expect(within(ligne).getByText("Ne peut pas être désactivé")).toBeTruthy();
    const aide = document.getElementById(bascule.getAttribute("aria-describedby") ?? "");
    expect(aide?.textContent).toBe("Le compte administrateur ne peut pas être désactivé.");
    fireEvent.click(bascule);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(changerAcces).not.toHaveBeenCalled();
  });
});

describe("dialogues de confirmation", () => {
  it("désactivation : titre, texte, « Annuler » (focus) puis « Désactiver » à droite, action destructive", async () => {
    await afficher([admin, compte(1)]);
    fireEvent.click(interrupteur(1));
    const d = screen.getByRole("alertdialog", { name: "Désactiver ce compte ?" });
    expect(
      screen.getByText("La personne ne pourra plus utiliser Ragsco tant que vous ne l'aurez pas réactivé."),
    ).toBeTruthy();
    const boutons = d.querySelectorAll("button");
    expect(boutons[0].textContent).toBe("Annuler");
    expect(boutons[1].textContent).toBe("Désactiver");
    expect(boutons[1].className).toContain("bg-danger");
    expect(document.activeElement).toBe(boutons[0]); // focus par défaut sur « Annuler »
    expect(changerAcces).not.toHaveBeenCalled();
  });

  it("réactivation : « Réactiver ce compte ? », « Annuler » puis « Réactiver » (action non destructive)", async () => {
    await afficher([admin, compte(1, { actif: false })]);
    fireEvent.click(interrupteur(1));
    const d = screen.getByRole("alertdialog", { name: "Réactiver ce compte ?" });
    expect(screen.getByText("La personne pourra de nouveau se connecter.")).toBeTruthy();
    const boutons = d.querySelectorAll("button");
    expect([boutons[0].textContent, boutons[1].textContent]).toEqual(["Annuler", "Réactiver"]);
    expect(boutons[1].className).not.toContain("bg-danger");
    expect(document.activeElement).toBe(boutons[0]);
  });

  it("Échap ferme sans effet et rend le focus à l'interrupteur ; « Annuler » aussi", async () => {
    await afficher([admin, compte(1)]);
    const bascule = interrupteur(1);
    fireEvent.click(bascule);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(bascule);
    fireEvent.click(bascule);
    fireEvent.click(screen.getByRole("button", { name: "Annuler" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(bascule);
    expect(changerAcces).not.toHaveBeenCalled();
    expect(bascule.getAttribute("aria-checked")).toBe("true");
  });

  it("Tab et Maj+Tab restent piégés dans le dialogue", async () => {
    await afficher([admin, compte(1)]);
    fireEvent.click(interrupteur(1));
    const [annuler, desactiver] = Array.from(screen.getByRole("alertdialog").querySelectorAll("button"));
    desactiver.focus();
    fireEvent.keyDown(document.activeElement as Element, { key: "Tab" });
    expect(document.activeElement).toBe(annuler);
    fireEvent.keyDown(document.activeElement as Element, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(desactiver);
  });
});

describe("changement d'accès", () => {
  it("désactivation : une requête avec seulement {actif:false}, ligne mise à jour sans rechargement, toast role=status", async () => {
    await afficher([admin, compte(1), compte(2)]);
    changerAcces.mockResolvedValue(compte(1, { actif: false }));
    fireEvent.click(interrupteur(1));
    fireEvent.click(screen.getByRole("button", { name: "Désactiver" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(changerAcces).toHaveBeenCalledTimes(1);
    expect(changerAcces).toHaveBeenCalledWith(ID(1), false);
    expect(interrupteur(1).getAttribute("aria-checked")).toBe("false");
    expect(within(screen.getAllByTestId("ligne-etudiant")[1]).getByText("Désactivé")).toBeTruthy();
    expect(within(screen.getAllByRole("status").find((s) => s.textContent)!).getByText("Compte désactivé")).toBeTruthy();
    expect(listerEtudiants).toHaveBeenCalledTimes(1); // aucun rechargement de la liste
    expect(interrupteur(2).getAttribute("aria-checked")).toBe("true"); // les autres lignes sont intactes
    expect(document.activeElement).toBe(interrupteur(1)); // focus rendu au déclencheur
  });

  it("réactivation : {actif:true}, ligne à jour, toast « Compte réactivé »", async () => {
    await afficher([admin, compte(1, { actif: false })]);
    changerAcces.mockResolvedValue(compte(1));
    fireEvent.click(interrupteur(1));
    fireEvent.click(screen.getByRole("button", { name: "Réactiver" }));
    await screen.findByText("Compte réactivé");
    expect(changerAcces).toHaveBeenCalledWith(ID(1), true);
    expect(interrupteur(1).getAttribute("aria-checked")).toBe("true");
  });

  it("un double clic sur la confirmation ne produit qu'une seule requête", async () => {
    await afficher([admin, compte(1)]);
    let fin: (c: unknown) => void = () => {};
    changerAcces.mockReturnValue(new Promise((r) => (fin = r)));
    fireEvent.click(interrupteur(1));
    const confirmer = screen.getByRole("button", { name: "Désactiver" });
    fireEvent.click(confirmer);
    fireEvent.click(confirmer);
    fireEvent.click(confirmer);
    expect(changerAcces).toHaveBeenCalledTimes(1);
    expect((screen.getByRole("button", { name: "Désactiver" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.keyDown(document, { key: "Escape" }); // pas pendant la requête
    expect(screen.getByRole("alertdialog")).toBeTruthy();
    await act(async () => fin(compte(1, { actif: false })));
    expect(changerAcces).toHaveBeenCalledTimes(1);
  });

  it("échec réseau ou 5xx : ligne inchangée, message dans le dialogue, nouvelle tentative possible", async () => {
    await afficher([admin, compte(1)]);
    changerAcces.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    fireEvent.click(interrupteur(1));
    fireEvent.click(screen.getByRole("button", { name: "Désactiver" }));
    const alerte = await screen.findByRole("alert");
    expect(alerte.textContent).toContain("momentanément indisponible");
    expect(screen.getByRole("alertdialog")).toBeTruthy();
    expect(interrupteur(1).getAttribute("aria-checked")).toBe("true");
    expect(within(screen.getAllByTestId("ligne-etudiant")[1]).getByText("Actif")).toBeTruthy();
    expect(screen.queryByText("Compte désactivé")).toBeNull();
    changerAcces.mockResolvedValueOnce(compte(1, { actif: false }));
    fireEvent.click(screen.getByRole("button", { name: "Désactiver" }));
    await screen.findByText("Compte désactivé");
    expect(changerAcces).toHaveBeenCalledTimes(2);
    expect(interrupteur(1).getAttribute("aria-checked")).toBe("false");
  });

  it("ADMIN_NON_DESACTIVABLE (improbable) : message dédié, ligne inchangée", async () => {
    await afficher([admin, compte(1)]);
    changerAcces.mockRejectedValue(new ErreurApi("ADMIN_NON_DESACTIVABLE", 409));
    fireEvent.click(interrupteur(1));
    fireEvent.click(screen.getByRole("button", { name: "Désactiver" }));
    const alerte = await screen.findByRole("alert");
    expect(alerte.textContent).toBe("Le compte administrateur ne peut pas être désactivé.");
    expect(interrupteur(1).getAttribute("aria-checked")).toBe("true");
  });

  it("COMPTE_INTROUVABLE : message dédié", async () => {
    await afficher([admin, compte(1)]);
    changerAcces.mockRejectedValue(new ErreurApi("COMPTE_INTROUVABLE", 404));
    fireEvent.click(interrupteur(1));
    fireEvent.click(screen.getByRole("button", { name: "Désactiver" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Ce compte n'existe plus.");
  });
});
