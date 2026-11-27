import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MESSAGES_ERREURS, TEXTES_REPONSE, TEXTES_RETRAIT } from "@/lib/messages";
import type { EnvoiLocal } from "@/lib/sessions/envoi";
import { texteAnnonceFin } from "./envoi-en-direct";
import { DELAI_BLOCS_MS, DELAI_RENDU_MS, Reponse } from "./reponse";
import { ZoneMessages } from "./zone-messages";

const scrollTo = () => window.scrollTo as unknown as ReturnType<typeof vi.fn>;

function geometrie(scrollY: number, scrollHeight = 3000, innerHeight = 800) {
  Object.defineProperty(window, "scrollY", { configurable: true, value: scrollY });
  Object.defineProperty(window, "innerHeight", { configurable: true, value: innerHeight });
  Object.defineProperty(document.documentElement, "scrollHeight", { configurable: true, value: scrollHeight });
}
const defiler = (y: number) => {
  geometrie(y);
  act(() => {
    window.dispatchEvent(new Event("scroll"));
  });
};
const molette = (deltaY: number) =>
  act(() => {
    window.dispatchEvent(new WheelEvent("wheel", { deltaY }));
  });
const toucher = (type: "touchstart" | "touchmove", clientY: number) =>
  act(() => {
    const e = new Event(type) as Event & { touches: { clientY: number }[] };
    e.touches = [{ clientY }];
    window.dispatchEvent(e);
  });
const touche = (key: string, cible: Element | Window = window) =>
  act(() => {
    cible.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
  });
const bouton = () => screen.queryByRole("button", { name: TEXTES_REPONSE.allerEnBas });

// matchMedia pilotable (bascule de prefers-reduced-motion en cours de flux).
function mediaPilotable(initial: boolean) {
  let actif = initial;
  const ecouteurs = new Set<() => void>();
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: (q: string) => ({
      get matches() {
        return actif && q.includes("prefers-reduced-motion");
      },
      media: q,
      addEventListener: (_: string, f: () => void) => ecouteurs.add(f),
      removeEventListener: (_: string, f: () => void) => ecouteurs.delete(f),
    }),
  });
  return (valeur: boolean) =>
    act(() => {
      actif = valeur;
      ecouteurs.forEach((f) => f());
    });
}

beforeEach(() => {
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  geometrie(2200);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  Reflect.deleteProperty(window, "scrollY");
  Reflect.deleteProperty(window, "innerHeight");
  Reflect.deleteProperty(document.documentElement, "scrollHeight");
  Reflect.deleteProperty(window, "matchMedia");
});

describe("suivi du défilement : intention explicite de remonter", () => {
  it("molette vers le haut puis événement scroll à moins de 48 px : le suivi n'est PAS réarmé", () => {
    const { rerender } = render(<ZoneMessages contenu={1}>x</ZoneMessages>);
    molette(-20);
    expect(bouton()).not.toBeNull();
    defiler(2180); // 20 px du bas : le scroll qui suit la molette
    expect(bouton()).not.toBeNull();
    scrollTo().mockClear();
    rerender(<ZoneMessages contenu={2}>xy</ZoneMessages>);
    expect(scrollTo()).not.toHaveBeenCalled();
    defiler(2160);
    expect(bouton()).not.toBeNull();
  });

  it("réarmé seulement en redescendant tout en bas ou par le bouton", () => {
    const { rerender } = render(<ZoneMessages contenu={1}>x</ZoneMessages>);
    molette(-5);
    defiler(2190); // 10 px : encore remonté
    expect(bouton()).not.toBeNull();
    defiler(2198); // 2 px : bas atteint
    expect(bouton()).toBeNull();
    scrollTo().mockClear();
    rerender(<ZoneMessages contenu={2}>xy</ZoneMessages>);
    expect(scrollTo()).toHaveBeenCalledTimes(1);
    molette(-5);
    fireEvent.click(bouton() as HTMLElement);
    expect(bouton()).toBeNull();
  });

  it("molette vers le bas ou en haut de page : aucune intention", () => {
    render(<ZoneMessages contenu={1}>x</ZoneMessages>);
    molette(40);
    expect(bouton()).toBeNull();
    geometrie(0);
    molette(-40);
    expect(bouton()).toBeNull();
  });

  it("tactile : glisser vers le bas de l'écran (remonter) arrête le suivi ; un tremblement non", () => {
    render(<ZoneMessages contenu={1}>x</ZoneMessages>);
    toucher("touchstart", 300);
    toucher("touchmove", 303);
    expect(bouton()).toBeNull();
    toucher("touchmove", 340);
    expect(bouton()).not.toBeNull();
  });

  it("tactile : glisser vers le haut de l'écran (descendre) ne remonte pas", () => {
    render(<ZoneMessages contenu={1}>x</ZoneMessages>);
    toucher("touchstart", 300);
    toucher("touchmove", 200);
    expect(bouton()).toBeNull();
  });

  it.each(["ArrowUp", "PageUp", "Home"])("touche %s : remonte", (cle) => {
    render(<ZoneMessages contenu={1}>x</ZoneMessages>);
    touche(cle);
    expect(bouton()).not.toBeNull();
  });

  it("touche Haut dans un champ de saisie ou touche sans rapport : ignorée", () => {
    render(
      <>
        <ZoneMessages contenu={1}>x</ZoneMessages>
        <textarea data-testid="champ" />
      </>,
    );
    touche("ArrowUp", screen.getByTestId("champ"));
    touche("ArrowDown");
    touche("a");
    expect(bouton()).toBeNull();
  });

  it("le bouton « Aller en bas » est hors de la région aria-live polite", () => {
    render(<ZoneMessages contenu={1}>x</ZoneMessages>);
    molette(-20);
    expect(bouton()?.closest('[aria-live="polite"]')).toBeNull();
    expect(screen.getByRole("region").getAttribute("aria-live")).toBe("polite");
  });
});

describe("suivi sous mouvement réduit : sur le texte AFFICHÉ", () => {
  it("la page ne suit qu'au rendu de chaque bloc, pas à la réception", () => {
    mediaPilotable(true);
    vi.useFakeTimers();
    const { rerender } = render(
      <ZoneMessages>
        <Reponse texte="" enGeneration />
      </ZoneMessages>,
    );
    scrollTo().mockClear();
    rerender(
      <ZoneMessages>
        <Reponse texte="Un premier fragment" enGeneration />
      </ZoneMessages>,
    );
    expect(scrollTo()).not.toHaveBeenCalled();
    act(() => {
      vi.advanceTimersByTime(DELAI_BLOCS_MS);
    });
    expect(screen.getByText("Un premier fragment")).toBeTruthy();
    expect(scrollTo()).toHaveBeenCalled();
    // Remonté : le bloc suivant ne tire plus la page.
    molette(-20);
    scrollTo().mockClear();
    rerender(
      <ZoneMessages>
        <Reponse texte="Un premier fragment et la suite" enGeneration />
      </ZoneMessages>,
    );
    act(() => {
      vi.advanceTimersByTime(DELAI_BLOCS_MS);
    });
    expect(screen.getByText("Un premier fragment et la suite")).toBeTruthy();
    expect(scrollTo()).not.toHaveBeenCalled();
  });
});

describe("Reponse : démontage et bascule de mouvement réduit en cours de flux", () => {
  it("démontage pendant la génération : aucune erreur, minuteurs nettoyés", () => {
    vi.useFakeTimers();
    const erreurs = vi.spyOn(console, "error").mockImplementation(() => {});
    const { rerender, unmount } = render(<Reponse texte="a" enGeneration />);
    rerender(<Reponse texte="ab" enGeneration />);
    unmount();
    act(() => {
      vi.advanceTimersByTime(5000);
    });
    expect(vi.getTimerCount()).toBe(0);
    expect(erreurs).not.toHaveBeenCalled();
  });

  it("le texte regroupé est affiché au plus tard après le délai, puis tout à la fin", () => {
    vi.useFakeTimers();
    const { rerender } = render(<Reponse texte="" enGeneration />);
    rerender(<Reponse texte="Début" enGeneration />);
    expect(screen.queryByText("Début")).toBeNull();
    act(() => {
      vi.advanceTimersByTime(DELAI_RENDU_MS);
    });
    expect(screen.getByText("Début")).toBeTruthy();
    rerender(<Reponse texte="Début et fin" enGeneration />);
    rerender(<Reponse texte="Début et fin" />);
    expect(screen.getByText("Début et fin")).toBeTruthy();
  });

  it("bascule de reduced-motion pendant le flux : curseur retiré puis rétabli, texte jamais perdu", () => {
    const basculer = mediaPilotable(false);
    vi.useFakeTimers();
    const { rerender } = render(<Reponse texte={"Un.\n\nDeux"} enGeneration animee />);
    act(() => {
      vi.advanceTimersByTime(DELAI_RENDU_MS);
    });
    expect(screen.getByRole("article").querySelector("[data-curseur]")).not.toBeNull();
    basculer(true);
    expect(screen.getByRole("article").querySelector("[data-curseur]")).toBeNull();
    expect(screen.getByRole("article").className).not.toContain("anim-reponse");
    rerender(<Reponse texte={"Un.\n\nDeux et trois"} enGeneration animee />);
    act(() => {
      vi.advanceTimersByTime(DELAI_BLOCS_MS);
    });
    expect(screen.getByText("Deux et trois")).toBeTruthy();
    basculer(false);
    expect(screen.getByRole("article").querySelector("[data-curseur]")).not.toBeNull();
    rerender(<Reponse texte={"Un.\n\nDeux et trois"} />);
    expect(screen.getByText("Deux et trois")).toBeTruthy();
  });
});

describe("annonce de fin par statut", () => {
  const base: EnvoiLocal = {
    clientMessageId: "c",
    question: "Q",
    phase: "termine",
    texte: "R",
    fin: { nom: "fin", messageId: "m", statut: "ok", decision: "cours", issue: "ok", webNonConsulte: false, sujetSensible: false },
    codePanne: null,
    etapes: [],
      sources: null,
    retiree: false,
  };
  const avecFin = (extra: Partial<NonNullable<EnvoiLocal["fin"]>>, reste: Partial<EnvoiLocal> = {}): EnvoiLocal => ({
    ...base,
    ...reste,
    fin: { ...base.fin!, ...extra },
  });

  it("statut ok et issue ok : « La réponse est prête. »", () => {
    expect(texteAnnonceFin(base)).toBe(TEXTES_REPONSE.reponsePrete);
  });
  it("AUCUNE_SOURCE_FIABLE : la mention fixe, jamais « prête »", () => {
    expect(texteAnnonceFin(avecFin({ issue: "AUCUNE_SOURCE_FIABLE", decision: null }))).toBe(MESSAGES_ERREURS.AUCUNE_SOURCE_FIABLE);
  });
  it.each(["interrompue", "erreur", "retiree"])("statut %s avec issue ok : pas de « prête »", (statut) => {
    expect(texteAnnonceFin(avecFin({ statut }))).not.toBe(TEXTES_REPONSE.reponsePrete);
  });
  it("issue inconnue : rien", () => {
    expect(texteAnnonceFin(avecFin({ issue: "AUTRE" }))).toBe("");
  });
  it("retrait : « Réponse retirée. » suivi du texte du bandeau (adapté story 5.8)", () => {
    expect(texteAnnonceFin(avecFin({ statut: "retiree" }, { retiree: true, motifRetrait: "sources_insuffisantes" }))).toBe(
      `Réponse retirée. ${TEXTES_RETRAIT.motifs.sources_insuffisantes}`,
    );
  });
  it("panne : rien (son propre role=alert l'annonce) ; en cours : rien", () => {
    expect(texteAnnonceFin({ ...base, codePanne: "FOURNISSEUR_IA_INDISPONIBLE" })).toBe("");
    expect(texteAnnonceFin({ ...base, phase: "en_cours", fin: null })).toBe("");
  });
});
