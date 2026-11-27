import { useState } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Composer, type ErreurCompositeur, type SurEnvoyer } from "./composer";
import { TEXTES_COMPOSITEUR } from "@/lib/messages";

function simulerPointeur(fin: boolean) {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: (requete: string) => ({
      matches: requete.includes("pointer: fine") ? fin : false,
      media: requete,
      addEventListener: () => {},
      removeEventListener: () => {},
    }),
  });
}

function Hote({
  surEnvoyer,
  initial = "",
  erreur = null,
}: {
  surEnvoyer: SurEnvoyer;
  initial?: string;
  erreur?: ErreurCompositeur;
}) {
  const [valeur, setValeur] = useState(initial);
  return <Composer valeur={valeur} surChangement={setValeur} surEnvoyer={surEnvoyer} erreur={erreur} />;
}

const champ = () => screen.getByRole("textbox", { name: TEXTES_COMPOSITEUR.libelle }) as HTMLTextAreaElement;
const saisir = (v: string) => fireEvent.change(champ(), { target: { value: v } });
const entree = (opts: KeyboardEventInit & { keyCode?: number } = {}) =>
  fireEvent.keyDown(champ(), { key: "Enter", ...opts });
const bouton = () => screen.getByRole("button", { name: TEXTES_COMPOSITEUR.envoyer });
const COMPTEUR_1612 = "1 612 / 2 000";
const spanExact = (texte: string) =>
  screen.getByText((_, el) => el?.tagName === "SPAN" && el.textContent === texte);

afterEach(() => {
  cleanup();
  // @ts-expect-error retrait du simulacre
  delete window.matchMedia;
});

describe("Composer", () => {
  it("expose le libellé, le placeholder, la note et le nom du bouton d'envoi", () => {
    render(<Hote surEnvoyer={() => {}} />);
    expect(champ().getAttribute("placeholder")).toBe("Posez une question sur vos cours…");
    expect(screen.getByText(TEXTES_COMPOSITEUR.note)).toBeTruthy();
    expect(champ().getAttribute("aria-describedby")).toContain(screen.getByText(TEXTES_COMPOSITEUR.note).id);
    expect(bouton().textContent).toBe("");
    expect(bouton().getAttribute("aria-label")).toBe("Envoyer la question");
  });

  it("ordre de tabulation : champ puis bouton, tous deux atteignables", () => {
    render(<Hote surEnvoyer={() => {}} />);
    expect(champ().compareDocumentPosition(bouton()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(champ().tabIndex).toBe(0);
    expect(bouton().tabIndex).toBe(0);
    expect((bouton() as HTMLButtonElement).disabled).toBe(false);
  });

  it("pointeur fin : Entrée envoie (sans saut de ligne), Maj+Entrée n'envoie pas", () => {
    simulerPointeur(true);
    const envoi = vi.fn();
    render(<Hote surEnvoyer={envoi} />);
    saisir("Bonjour");
    expect(entree({ shiftKey: true })).toBe(true); // non annulé : saut de ligne
    expect(envoi).not.toHaveBeenCalled();
    expect(entree()).toBe(false); // annulé : aucun saut de ligne inséré
    expect(envoi).toHaveBeenCalledTimes(1);
    expect(envoi).toHaveBeenCalledWith("Bonjour");
  });

  it("sans matchMedia : Entrée envoie (ordinateur supposé)", () => {
    const envoi = vi.fn();
    render(<Hote surEnvoyer={envoi} />);
    saisir("Sans media");
    entree();
    expect(envoi).toHaveBeenCalledWith("Sans media");
  });

  it("pointeur grossier : Entrée n'envoie pas (saut de ligne), le bouton envoie", () => {
    simulerPointeur(false);
    const envoi = vi.fn();
    render(<Hote surEnvoyer={envoi} />);
    saisir("Une\ndeux");
    expect(entree()).toBe(true);
    expect(envoi).not.toHaveBeenCalled();
    fireEvent.click(bouton());
    expect(envoi).toHaveBeenCalledWith("Une\ndeux");
  });

  it("composition IME : Entrée ne l'envoie jamais (isComposing, keyCode 229, événements de composition)", () => {
    simulerPointeur(true);
    const envoi = vi.fn();
    render(<Hote surEnvoyer={envoi} />);
    saisir("にほん");
    expect(entree({ isComposing: true })).toBe(true);
    expect(entree({ keyCode: 229 })).toBe(true);
    fireEvent.compositionStart(champ());
    expect(entree()).toBe(true);
    fireEvent.compositionEnd(champ());
    expect(envoi).not.toHaveBeenCalled();
    entree();
    expect(envoi).toHaveBeenCalledTimes(1);
  });

  it("vide ou espaces : bouton aria-disabled, aucun envoi, reste focalisable", () => {
    simulerPointeur(true);
    const envoi = vi.fn();
    render(<Hote surEnvoyer={envoi} />);
    expect(bouton().getAttribute("aria-disabled")).toBe("true");
    expect(bouton().className).toContain("aria-disabled:opacity-50");
    expect(bouton().className).toContain("aria-disabled:pointer-events-none");
    act(() => bouton().focus());
    expect(document.activeElement).toBe(bouton());
    expect(fireEvent.click(bouton())).toBe(false); // clic annulé
    saisir("   \n ");
    expect(bouton().getAttribute("aria-disabled")).toBe("true");
    entree();
    fireEvent.click(bouton());
    expect(envoi).not.toHaveBeenCalled();
    saisir("a");
    expect(bouton().getAttribute("aria-disabled")).toBeNull();
  });

  it("aucun compteur sous 1 600 caractères", () => {
    render(<Hote surEnvoyer={() => {}} initial={"a".repeat(1599)} />);
    expect(screen.queryByText(TEXTES_COMPOSITEUR.compteurLibelle)).toBeNull();
    expect(screen.getByRole("status").textContent).toBe("");
  });

  it("compteur à partir de 1 600 : séparateur U+202F, warning, icône, libellé, annonce unique", () => {
    render(<Hote surEnvoyer={() => {}} initial={"a".repeat(1612)} />);
    const compteur = spanExact(COMPTEUR_1612);
    const ligne = compteur.parentElement!;
    expect(ligne.className).toContain("text-warning");
    expect(ligne.className).not.toContain("accent");
    expect(ligne.querySelector("svg")).toBeTruthy();
    expect(screen.getByText(TEXTES_COMPOSITEUR.compteurLibelle)).toBeTruthy();
    expect(champ().getAttribute("aria-describedby")).toContain(ligne.id);
    // Région d'état : texte fixe (annoncé une fois), qui ne change pas à chaque frappe.
    expect(screen.getByRole("status").textContent).toBe(TEXTES_COMPOSITEUR.approche);
    saisir("a".repeat(1613));
    expect(screen.getByRole("status").textContent).toBe(TEXTES_COMPOSITEUR.approche);
    expect(screen.queryByText(TEXTES_COMPOSITEUR.trop)).toBeNull();
    expect(bouton().getAttribute("aria-disabled")).toBeNull();
  });

  it("2 000 points de code (émojis) acceptés, 2 001 bloqués ; espaces de bord non comptés", () => {
    simulerPointeur(true);
    const envoi = vi.fn();
    render(<Hote surEnvoyer={envoi} initial={"😀".repeat(2000)} />);
    expect(bouton().getAttribute("aria-disabled")).toBeNull();
    expect(screen.queryByText(TEXTES_COMPOSITEUR.trop)).toBeNull();
    saisir("  " + "a".repeat(2000) + "  ");
    expect(bouton().getAttribute("aria-disabled")).toBeNull();
    saisir("😀".repeat(2001));
    expect(bouton().getAttribute("aria-disabled")).toBe("true");
    const message = screen.getByText(TEXTES_COMPOSITEUR.trop);
    expect(message.getAttribute("role")).toBe("alert");
    expect(champ().getAttribute("aria-describedby")).toContain(message.id);
    // Au-delà de la limite l'alerte prend le relais de la région d'état.
    expect(screen.getByRole("status").textContent).toBe("");
    fireEvent.click(bouton());
    entree();
    expect(envoi).not.toHaveBeenCalled();
  });

  it("erreur serveur QUESTION_TROP_LONGUE : même message en alerte, saisie conservée", () => {
    render(<Hote surEnvoyer={() => {}} initial="Ma question" erreur="QUESTION_TROP_LONGUE" />);
    const message = screen.getByRole("alert");
    expect(message.textContent).toBe(TEXTES_COMPOSITEUR.trop);
    expect(champ().value).toBe("Ma question");
    expect(champ().getAttribute("aria-describedby")).toContain(message.id);
  });

  it("succès synchrone sans résultat : champ vidé", async () => {
    simulerPointeur(true);
    render(<Hote surEnvoyer={() => {}} />);
    saisir("Question");
    entree();
    await waitFor(() => expect(champ().value).toBe(""));
  });

  it("échec : saisie conservée ; succès : vidée", async () => {
    simulerPointeur(true);
    let ok = false;
    const envoi = vi.fn(async () => ok);
    render(<Hote surEnvoyer={envoi} />);
    saisir("Question");
    entree();
    await waitFor(() => expect(envoi).toHaveBeenCalledTimes(1));
    await act(async () => {});
    expect(champ().value).toBe("Question");
    ok = true;
    entree();
    await waitFor(() => expect(champ().value).toBe(""));
    expect(envoi).toHaveBeenCalledTimes(2);
  });

  it("double Entrée pendant l'envoi : un seul appel ; saisie tapée pendant l'attente non effacée", async () => {
    simulerPointeur(true);
    let finir!: () => void;
    const envoi = vi.fn(() => new Promise<void>((r) => (finir = r)));
    render(<Hote surEnvoyer={envoi} />);
    saisir("Question");
    entree();
    entree();
    fireEvent.click(bouton());
    expect(envoi).toHaveBeenCalledTimes(1);
    saisir("Question suivante");
    await act(async () => finir());
    expect(champ().value).toBe("Question suivante");
  });

  it("recalcule la hauteur au redimensionnement de la fenêtre", () => {
    render(<Hote surEnvoyer={() => {}} />);
    const el = champ();
    Object.defineProperty(el, "scrollHeight", { configurable: true, value: 100 });
    act(() => {
      window.dispatchEvent(new Event("resize"));
    });
    expect(el.style.height).toBe("100px");
  });
});
