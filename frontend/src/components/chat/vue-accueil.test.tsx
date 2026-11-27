import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { memoriserProfil, purgerProfil, type Profil } from "@/lib/auth/session";
import { lireBrouillon } from "@/lib/brouillons";
import { TEXTES_ACCUEIL, TEXTES_COMPOSITEUR, salutation } from "@/lib/messages";
import { useBrouillon } from "./use-brouillon";
import { prenomDuProfil, VueAccueil } from "./vue-accueil";

const PROFIL: Profil = {
  id: "00000000-0000-0000-0000-000000000001",
  email: "a@example.com",
  nom: "Marie Dupont",
  actif: true,
  role: "etudiant",
  mode_affichage: "systeme",
  information_vue: true,
};

const champ = () => screen.getByRole("textbox", { name: TEXTES_COMPOSITEUR.libelle }) as HTMLTextAreaElement;
const saisir = (v: string) => fireEvent.change(champ(), { target: { value: v } });
const soumettre = () => fireEvent.submit(champ().closest("form")!);
const suggestion = (i: number) => screen.getByRole("button", { name: TEXTES_ACCUEIL.suggestions[i] });
const ancre = () => screen.getByTestId("vue-accueil").getAttribute("data-compositeur");

function simulerViewport(props: { height: number; offsetTop: number; scale?: number }) {
  const vv = Object.assign(new EventTarget(), { scale: 1, ...props });
  Object.defineProperty(window, "visualViewport", { configurable: true, writable: true, value: vv });
  Object.defineProperty(window, "innerHeight", { configurable: true, value: 800 });
  return vv;
}

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  purgerProfil();
  window.localStorage.clear();
  // @ts-expect-error retrait du simulacre
  delete window.visualViewport;
});

describe("salutation", () => {
  it("avec prénom : « Bonjour Marie » (premier mot du nom)", () => {
    memoriserProfil(PROFIL);
    render(<VueAccueil />);
    expect(screen.getByText("Bonjour Marie")).toBeTruthy();
  });

  it("sans nom ou sans profil : « Bonjour » seul", () => {
    memoriserProfil({ ...PROFIL, nom: null });
    render(<VueAccueil />);
    expect(screen.getByText("Bonjour")).toBeTruthy();
    cleanup();
    purgerProfil();
    render(<VueAccueil />);
    expect(screen.getByText("Bonjour")).toBeTruthy();
  });

  it("prénom très long : la salutation peut se couper (pas de défilement horizontal à 320 px)", () => {
    const long = "Anne-Marie-Charlotte-Wolfeschlegelsteinhausenbergerdorff".repeat(2);
    memoriserProfil({ ...PROFIL, nom: `${long} Dupont` });
    render(<VueAccueil />);
    const p = screen.getByText(`Bonjour ${long}`);
    expect(p.className).toContain("break-words");
    expect(p.className).toContain("min-w-0");
  });

  it("fonctions pures", () => {
    expect(prenomDuProfil("  Jean-Luc   Martin ")).toBe("Jean-Luc");
    expect(prenomDuProfil("   ")).toBeNull();
    expect(prenomDuProfil(null)).toBeNull();
    expect(salutation(undefined)).toBe("Bonjour");
    expect(salutation("Léa")).toBe("Bonjour Léa");
  });
});

describe("contenu de l'Accueil", () => {
  it("titre, sous-titre et 4 suggestions exactes, sans sous-titre de matière", () => {
    render(<VueAccueil />);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Que souhaitez-vous apprendre aujourd'hui ?",
    );
    expect(
      screen.getByText(
        "Ragsco répond à partir des cours, TD, TP et anciens sujets disponibles. Chaque réponse cite ses sources ; une recherche web complète si les documents ne suffisent pas.",
      ),
    ).toBeTruthy();
    const boutons = screen.getAllByRole("button").filter((b) => b.closest("ul"));
    expect(boutons.map((b) => b.textContent)).toEqual([
      "Explique-moi les bases du Machine Learning.",
      "Quelle différence entre TCP et UDP ?",
      "Quelle est la différence entre une API REST et GraphQL ?",
      "Qu'est-ce que TCP et comment fiabilise-t-il la transmission ?",
    ]);
    expect(boutons.every((b) => b.className.includes("min-h-touch"))).toBe(true);
    expect(screen.getByRole("list").className).toContain("grid-cols-1");
    expect(screen.getByRole("list").className).toContain("min-[821px]:grid-cols-2");
  });

  it("un tap sur une suggestion envoie directement la question", () => {
    const envoi = vi.fn();
    render(<VueAccueil surEnvoyer={envoi} />);
    fireEvent.click(suggestion(1));
    expect(envoi).toHaveBeenCalledTimes(1);
    expect(envoi).toHaveBeenCalledWith("Quelle différence entre TCP et UDP ?");
  });

  it("le compositeur est large et centré puis ancré après le premier envoi réussi", async () => {
    render(<VueAccueil />);
    expect(ancre()).toBe("centre");
    expect(screen.getByTestId("zone-compositeur").className).toContain("min-[821px]:static");
    fireEvent.click(suggestion(0));
    await waitFor(() => expect(ancre()).toBe("ancre"));
    expect(screen.getByTestId("zone-compositeur").className).not.toContain("min-[821px]:static");
  });

  it("sur mobile le compositeur est collé en bas avec la zone de sécurité", () => {
    render(<VueAccueil />);
    const classes = screen.getByTestId("zone-compositeur").className;
    expect(classes).toContain("sticky");
    expect(classes).toContain("bottom-0");
    expect(classes).toContain("env(safe-area-inset-bottom)");
  });
});

describe("brouillon de l'Accueil", () => {
  it("la saisie est conservée sous la clé de l'Accueil puis restaurée", () => {
    const { unmount } = render(<VueAccueil />);
    saisir("Ma question en cours");
    expect(lireBrouillon()).toBe("Ma question en cours");
    expect(window.localStorage.getItem("ragsco:brouillon:accueil")).toBe("Ma question en cours");
    unmount();
    render(<VueAccueil />);
    expect(champ().value).toBe("Ma question en cours");
  });

  it("envoi réussi : champ et brouillon vidés", async () => {
    const envoi = vi.fn();
    render(<VueAccueil surEnvoyer={envoi} />);
    saisir("Envoyez-moi");
    soumettre();
    await waitFor(() => expect(champ().value).toBe(""));
    expect(envoi).toHaveBeenCalledWith("Envoyez-moi");
    expect(lireBrouillon()).toBeNull();
  });

  it("envoi échoué (false, rejet, { ok: false }) : saisie et brouillon conservés", async () => {
    const echecs = [() => false, () => Promise.reject(new Error("panne")), () => ({ ok: false })];
    for (const echec of echecs) {
      const envoi = vi.fn(echec);
      const { unmount } = render(<VueAccueil surEnvoyer={envoi} />);
      saisir("Question fragile");
      soumettre();
      await waitFor(() => expect(envoi).toHaveBeenCalledTimes(1));
      await act(async () => {});
      expect(champ().value).toBe("Question fragile");
      expect(lireBrouillon()).toBe("Question fragile");
      expect(ancre()).toBe("centre");
      unmount();
      window.localStorage.clear();
    }
  });

  it("envoi asynchrone : vidé seulement à la réussite, pas pendant l'attente", async () => {
    let finir!: () => void;
    const envoi = vi.fn(() => new Promise<void>((r) => (finir = r)));
    render(<VueAccueil surEnvoyer={envoi} />);
    saisir("En attente");
    soumettre();
    await act(async () => {});
    expect(champ().value).toBe("En attente");
    await act(async () => finir());
    await waitFor(() => expect(champ().value).toBe(""));
  });

  it("double envoi (double Entrée, double clic, suggestion pendant l'envoi) : un seul appel", async () => {
    let finir!: () => void;
    const envoi = vi.fn(() => new Promise<void>((r) => (finir = r)));
    render(<VueAccueil surEnvoyer={envoi} />);
    saisir("Une fois");
    fireEvent.keyDown(champ(), { key: "Enter" });
    fireEvent.keyDown(champ(), { key: "Enter" });
    fireEvent.click(screen.getByRole("button", { name: TEXTES_COMPOSITEUR.envoyer }));
    fireEvent.click(suggestion(0));
    fireEvent.click(suggestion(0));
    await act(async () => {});
    expect(envoi).toHaveBeenCalledTimes(1);
    expect(suggestion(0).getAttribute("aria-disabled")).toBe("true");
    await act(async () => finir());
    expect(suggestion(0).getAttribute("aria-disabled")).toBeNull();
  });

  it("double tap sur une suggestion : un seul envoi", () => {
    const envoi = vi.fn(() => new Promise<void>(() => {}));
    render(<VueAccueil surEnvoyer={envoi} />);
    fireEvent.click(suggestion(2));
    fireEvent.click(suggestion(2));
    expect(envoi).toHaveBeenCalledTimes(1);
  });

  it("une suggestion n'efface pas le brouillon en cours", async () => {
    const envoi = vi.fn();
    render(<VueAccueil surEnvoyer={envoi} />);
    saisir("Mon brouillon");
    fireEvent.click(suggestion(1));
    await waitFor(() => expect(ancre()).toBe("ancre"));
    expect(envoi).toHaveBeenCalledWith(TEXTES_ACCUEIL.suggestions[1]);
    expect(champ().value).toBe("Mon brouillon");
    expect(lireBrouillon()).toBe("Mon brouillon");
  });

  it("stockage indisponible : l'écran fonctionne sans brouillon", async () => {
    for (const methode of ["getItem", "setItem", "removeItem"] as const) {
      vi.spyOn(Storage.prototype, methode).mockImplementation(() => {
        throw new Error("indisponible");
      });
    }
    const envoi = vi.fn();
    render(<VueAccueil surEnvoyer={envoi} />);
    saisir("Sans stockage");
    expect(champ().value).toBe("Sans stockage");
    soumettre();
    await waitFor(() => expect(champ().value).toBe(""));
    expect(envoi).toHaveBeenCalledWith("Sans stockage");
  });

  it("l'erreur du serveur garde la saisie", () => {
    render(<VueAccueil erreur="QUESTION_TROP_LONGUE" />);
    saisir("Texte conservé");
    expect(screen.getByRole("alert").textContent).toBe(TEXTES_COMPOSITEUR.trop);
    expect(champ().value).toBe("Texte conservé");
  });
});

describe("useBrouillon", () => {
  it("ne fuit pas d'une Session à l'autre", () => {
    const { result, rerender } = renderHook(({ id }) => useBrouillon(id), {
      initialProps: { id: "a" as string | null },
    });
    act(() => result.current.changer("texte de A"));
    rerender({ id: "b" });
    expect(result.current.texte).toBe("");
    act(() => result.current.changer("texte de B"));
    expect(window.localStorage.getItem("ragsco:brouillon:a")).toBe("texte de A");
    rerender({ id: "a" });
    expect(result.current.texte).toBe("texte de A");
    rerender({ id: null });
    expect(result.current.texte).toBe("");
    expect(window.localStorage.getItem("ragsco:brouillon:b")).toBe("texte de B");
  });

  it("reprend le brouillon enregistré tant que rien n'a été tapé", () => {
    window.localStorage.setItem("ragsco:brouillon:accueil", "ancien brouillon");
    const { result } = renderHook(() => useBrouillon(null));
    expect(result.current.texte).toBe("ancien brouillon");
    act(() => result.current.changer("nouveau"));
    expect(result.current.texte).toBe("nouveau");
  });
});

describe("clavier virtuel", () => {
  it("remonte le compositeur de la hauteur masquée par le clavier", () => {
    const vv = simulerViewport({ height: 800, offsetTop: 0 });
    render(<VueAccueil />);
    const zone = screen.getByTestId("zone-compositeur");
    expect(zone.style.transform).toBe("");
    act(() => {
      vv.height = 500;
      vv.dispatchEvent(new Event("resize"));
    });
    expect(zone.style.transform).toBe("translateY(-300px)");
    act(() => {
      vv.height = 800;
      vv.dispatchEvent(new Event("resize"));
    });
    expect(zone.style.transform).toBe("");
  });

  it("ignore le pincement-zoom (échelle différente de 1)", () => {
    simulerViewport({ height: 400, offsetTop: 0, scale: 2 });
    render(<VueAccueil />);
    expect(screen.getByTestId("zone-compositeur").style.transform).toBe("");
  });

  it("tient compte du défilement du viewport visuel (offsetTop)", () => {
    simulerViewport({ height: 500, offsetTop: 100 });
    render(<VueAccueil />);
    expect(screen.getByTestId("zone-compositeur").style.transform).toBe("translateY(-200px)");
  });
});
