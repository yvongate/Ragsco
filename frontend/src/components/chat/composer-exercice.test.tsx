// Story 9.4 : la limite du compositeur vient du profil (`longueur_max_question`) ; absente, 2 000 comme avant.
import { useState } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Composer, type ErreurCompositeur, type SurEnvoyer } from "./composer";
import { memoriserProfil, purgerProfil, type Profil } from "@/lib/auth/session";
import {
  TEXTES_COMPOSITEUR,
  formaterNombre,
  seuilCompteur,
  texteApproche,
  texteCompteur,
  texteTropLong,
} from "@/lib/messages";

const PROFIL: Profil = {
  id: "00000000-0000-0000-0000-000000000001",
  email: "etudiant@example.com",
  nom: "Awa",
  actif: true,
  role: "etudiant",
  mode_affichage: "systeme",
  information_vue: true,
};

function Hote({ surEnvoyer = () => {}, erreur = null }: { surEnvoyer?: SurEnvoyer; erreur?: ErreurCompositeur }) {
  const [valeur, setValeur] = useState("");
  return <Composer valeur={valeur} surChangement={setValeur} surEnvoyer={surEnvoyer} erreur={erreur} />;
}

const champ = () => screen.getByRole("textbox", { name: TEXTES_COMPOSITEUR.libelle }) as HTMLTextAreaElement;
const saisir = (n: number) => fireEvent.change(champ(), { target: { value: "a".repeat(n) } });
const bouton = () => screen.getByRole("button", { name: TEXTES_COMPOSITEUR.envoyer });
// Comparaison exacte : les espaces insécables des nombres ne doivent pas être réduites par la recherche de texte.
const spanExact = (texte: string) => screen.getByText((_, el) => el?.tagName === "SPAN" && el.textContent === texte);
const compteur = () => screen.queryByText(TEXTES_COMPOSITEUR.compteurLibelle);

afterEach(() => {
  cleanup();
  purgerProfil();
});

describe("textes selon la limite", () => {
  it("à 2 000, les textes d'avant sont inchangés", () => {
    expect(seuilCompteur(2000)).toBe(1600);
    expect(texteTropLong(2000)).toBe(TEXTES_COMPOSITEUR.trop);
    expect(texteApproche(2000)).toBe(TEXTES_COMPOSITEUR.approche);
    expect(texteCompteur(1612)).toBe(`${formaterNombre(1612)} / ${formaterNombre(2000)}`);
  });

  it("à 12 000, la limite est nommée", () => {
    expect(seuilCompteur(12000)).toBe(9600);
    expect(texteCompteur(9600, 12000)).toBe(`${formaterNombre(9600)} / ${formaterNombre(12000)}`);
    expect(texteTropLong(12000)).toContain(formaterNombre(12000));
    expect(texteApproche(12000)).toContain(formaterNombre(12000));
  });
});

describe("Composer selon le profil", () => {
  it.each([
    ["sans profil", null],
    ["profil sans la valeur", PROFIL],
    ["profil à 2 000", { ...PROFIL, longueur_max_question: 2000 }],
  ])("%s : 2 000, compteur à 1 600", (_nom, profil) => {
    if (profil) memoriserProfil(profil);
    render(<Hote />);
    saisir(1599);
    expect(compteur()).toBeNull();
    saisir(1600);
    expect(compteur()).not.toBeNull();
    saisir(2001);
    expect(screen.getByRole("alert").textContent).toContain(TEXTES_COMPOSITEUR.trop);
    expect(champ().getAttribute("aria-invalid")).toBe("true");
    expect(bouton().getAttribute("aria-disabled")).toBe("true");
  });

  it("12 000 : au-delà de 2 000, ni compteur ni erreur, et l'envoi part", async () => {
    memoriserProfil({ ...PROFIL, longueur_max_question: 12000 });
    const envoi = vi.fn();
    render(<Hote surEnvoyer={envoi} />);
    saisir(9000);
    expect(compteur()).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(champ().getAttribute("aria-invalid")).toBeNull();
    expect(bouton().getAttribute("aria-disabled")).toBeNull();
    await act(async () => {
      fireEvent.click(bouton());
    });
    expect(envoi).toHaveBeenCalledWith("a".repeat(9000));
    await waitFor(() => expect(champ().value).toBe(""));
  });

  it("12 000 : compteur à 80 %, annonce unique, refus au-delà de la limite", () => {
    memoriserProfil({ ...PROFIL, longueur_max_question: 12000 });
    const envoi = vi.fn();
    render(<Hote surEnvoyer={envoi} />);
    saisir(9600);
    expect(compteur()).not.toBeNull();
    expect(spanExact(texteApproche(12000))).toBeTruthy();
    expect(spanExact(texteCompteur(9600, 12000))).toBeTruthy();
    saisir(12000);
    expect(screen.queryByRole("alert")).toBeNull();
    saisir(12001);
    expect(screen.getByRole("alert").textContent).toContain(texteTropLong(12000));
    expect(bouton().getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(bouton());
    expect(envoi).not.toHaveBeenCalled();
  });

  it("refus du serveur d'une longue question : le refus de longueur d'une question, saisie conservée", async () => {
    memoriserProfil({ ...PROFIL, longueur_max_question: 12000 });
    const { rerender } = render(<Hote surEnvoyer={() => false} />);
    saisir(3000);
    await act(async () => {
      fireEvent.click(bouton());
    });
    rerender(<Hote surEnvoyer={() => false} erreur="QUESTION_TROP_LONGUE" />);
    expect(screen.getByRole("alert").textContent).toContain(TEXTES_COMPOSITEUR.trop);
    expect(champ().value).toBe("a".repeat(3000));
  });

  it("suit un profil mémorisé après l'affichage", () => {
    render(<Hote />);
    saisir(2500);
    expect(screen.getByRole("alert")).toBeTruthy();
    act(() => memoriserProfil({ ...PROFIL, longueur_max_question: 12000 }));
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
