import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MESSAGES_ERREURS, TEXTES_CONVERSATION, TEXTES_REPONSE, TEXTES_RETRAIT } from "@/lib/messages";
import { definirDelaiAdoption, reinitialiserEnvoi, type EnvoiLocal } from "@/lib/sessions/envoi";

const push = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: (...a: unknown[]) => push(...a) }) }));

const creerSession = vi.fn();
const envoyerQuestion = vi.fn();
const listerMessages = vi.fn();
vi.mock("@/lib/sessions/api", () => ({
  creerSession: (...a: unknown[]) => creerSession(...a),
  envoyerQuestion: (...a: unknown[]) => envoyerQuestion(...a),
  listerMessages: (...a: unknown[]) => listerMessages(...a),
}));

import type { MessageSession } from "@/lib/sessions/api";
import { AccueilConnecte } from "./accueil-connecte";
import { EnvoiEnDirect } from "./envoi-en-direct";
import { Reponse, DELAI_BLOCS_MS } from "./reponse";
import { VueSession } from "./vue-session";
import { ZoneMessages } from "./zone-messages";

const A = "00000000-0000-4000-8000-00000000000a";
const MSG = "00000000-0000-4000-8000-0000000000f1";
const QUESTION = "Qu'est-ce que TCP ?";
const tick = (ms = 10) => act(() => new Promise<void>((r) => setTimeout(r, ms)));

function mouvementReduit(actif: boolean) {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: (requete: string) => ({
      matches: actif && requete.includes("prefers-reduced-motion"),
      media: requete,
      addEventListener: () => {},
      removeEventListener: () => {},
    }),
  });
}

beforeEach(() => {
  push.mockReset();
  creerSession.mockReset();
  envoyerQuestion.mockReset();
  listerMessages.mockReset();
  reinitialiserEnvoi();
  window.localStorage.clear();
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  mouvementReduit(false);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  reinitialiserEnvoi();
  definirDelaiAdoption(5000);
  Reflect.deleteProperty(window, "matchMedia");
});

describe("Reponse (message-answer)", () => {
  it("sans bulle, pleine colonne, avatar de marque de 24 px décoratif, texte answer", () => {
    render(<Reponse texte="Bonjour" />);
    const article = screen.getByRole("article", { name: TEXTES_CONVERSATION.reponseDeRagsco });
    const avatar = within(article).getByTestId("avatar-marque");
    expect(avatar.getAttribute("aria-hidden")).toBe("true");
    expect(avatar.className).toContain("size-6");
    const contenu = article.children[1] as HTMLElement;
    expect(contenu.className).toContain("answer");
    expect(contenu.className).toContain("flex-1");
    expect(contenu.className).not.toContain("bg-surface");
    expect(contenu.className).not.toContain("rounded");
  });

  it("pendant la génération : curseur discret ; à la fin : plus de curseur", () => {
    const { rerender } = render(<Reponse texte="Début" enGeneration animee />);
    const article = screen.getByRole("article");
    expect(article.querySelector("[data-curseur]")).not.toBeNull();
    expect(article.className).toContain("anim-reponse");
    rerender(<Reponse texte="Début et fin." animee />);
    expect(screen.getByRole("article").querySelector("[data-curseur]")).toBeNull();
  });

  it("Réponse rechargée : ni curseur ni animation", () => {
    render(<Reponse texte="Texte" />);
    const article = screen.getByRole("article");
    expect(article.querySelector("[data-curseur]")).toBeNull();
    expect(article.className).not.toContain("anim-reponse");
  });

  it("les animations sont définies en CSS avec translation de 6 px et neutralisées sous mouvement réduit", async () => {
    const { readFileSync } = await import("node:fs");
    const { resolve } = await import("node:path");
    const css = readFileSync(resolve(process.cwd(), "src/app/globals.css"), "utf8");
    expect(css).toMatch(/@keyframes reponse-entree[\s\S]*translateY\(6px\)/);
    expect(css).toMatch(/@utility anim-reponse[\s\S]*prefers-reduced-motion: reduce[\s\S]*animation: none/);
    expect(css).toMatch(/@utility curseur-ecriture[\s\S]*prefers-reduced-motion: reduce[\s\S]*content: none/);
  });

  describe("sous prefers-reduced-motion", () => {
    beforeEach(() => {
      mouvementReduit(true);
      vi.useFakeTimers();
    });

    it("ni curseur ni translation", () => {
      render(<Reponse texte="Texte" enGeneration animee />);
      const article = screen.getByRole("article");
      expect(article.querySelector("[data-curseur]")).toBeNull();
      expect(article.className).not.toContain("anim-reponse");
    });

    it("texte affiché par blocs : tous les 500 ms au moins", () => {
      const { rerender } = render(<Reponse texte="" enGeneration />);
      rerender(<Reponse texte="Premier" enGeneration />);
      rerender(<Reponse texte="Premier fragment" enGeneration />);
      expect(screen.queryByText(/Premier/)).toBeNull();
      act(() => {
        vi.advanceTimersByTime(DELAI_BLOCS_MS - 1);
      });
      expect(screen.queryByText(/Premier/)).toBeNull();
      act(() => {
        vi.advanceTimersByTime(1);
      });
      expect(screen.getByText("Premier fragment")).toBeTruthy();
      rerender(<Reponse texte="Premier fragment suite" enGeneration />);
      expect(screen.queryByText(/suite/)).toBeNull();
      act(() => {
        vi.advanceTimersByTime(DELAI_BLOCS_MS);
      });
      expect(screen.getByText("Premier fragment suite")).toBeTruthy();
    });

    it("un paragraphe terminé est affiché sans attendre les 500 ms", () => {
      const { rerender } = render(<Reponse texte="Premier paragraphe." enGeneration />);
      rerender(<Reponse texte={"Premier paragraphe.\n\nSecond en cou"} enGeneration />);
      expect(screen.getByText("Premier paragraphe.")).toBeTruthy();
      expect(screen.queryByText(/Second/)).toBeNull();
      act(() => {
        vi.advanceTimersByTime(DELAI_BLOCS_MS);
      });
      expect(screen.getByText("Second en cou")).toBeTruthy();
    });

    it("la fin de génération affiche tout le texte aussitôt", () => {
      const { rerender } = render(<Reponse texte="Reçu" enGeneration />);
      rerender(<Reponse texte="Reçu puis le reste." enGeneration />);
      expect(screen.queryByText(/reste/)).toBeNull();
      rerender(<Reponse texte="Reçu puis le reste." />);
      expect(screen.getByText("Reçu puis le reste.")).toBeTruthy();
    });

    it("sans génération (Réponse rechargée) : tout le texte tout de suite", () => {
      render(<Reponse texte={"Un.\n\nDeux."} />);
      expect(screen.getByText("Deux.")).toBeTruthy();
    });
  });
});

describe("ZoneMessages : suivi du défilement et « Aller en bas »", () => {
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
  const bouton = () => screen.queryByRole("button", { name: TEXTES_REPONSE.allerEnBas });
  const scrollTo = () => window.scrollTo as unknown as ReturnType<typeof vi.fn>;

  beforeEach(() => geometrie(2200));
  afterEach(() => {
    Reflect.deleteProperty(window, "scrollY");
    Reflect.deleteProperty(window, "innerHeight");
    Reflect.deleteProperty(document.documentElement, "scrollHeight");
  });

  it("suit la Réponse tant que l'Étudiant n'est pas remonté ; aucun bouton", () => {
    const { rerender } = render(<ZoneMessages contenu={1}>x</ZoneMessages>);
    expect(scrollTo()).toHaveBeenCalledTimes(1);
    rerender(<ZoneMessages contenu={2}>xy</ZoneMessages>);
    rerender(<ZoneMessages contenu={3}>xyz</ZoneMessages>);
    expect(scrollTo()).toHaveBeenCalledTimes(3);
    expect(scrollTo()).toHaveBeenLastCalledWith({ top: 3000, behavior: "auto" });
    expect(bouton()).toBeNull();
  });

  it("dès qu'il remonte : arrêt du suivi et bouton « Aller en bas »", () => {
    const { rerender } = render(<ZoneMessages contenu={1}>x</ZoneMessages>);
    defiler(1500);
    expect(bouton()).not.toBeNull();
    scrollTo().mockClear();
    rerender(<ZoneMessages contenu={2}>xy</ZoneMessages>);
    rerender(<ZoneMessages contenu={3}>xyz</ZoneMessages>);
    expect(scrollTo()).not.toHaveBeenCalled();
  });

  it("molette vers le haut : même effet", () => {
    render(<ZoneMessages contenu={1}>x</ZoneMessages>);
    act(() => {
      window.dispatchEvent(new WheelEvent("wheel", { deltaY: -40 }));
    });
    expect(bouton()).not.toBeNull();
  });

  it("le bouton ramène en bas, reprend le suivi et disparaît", () => {
    const { rerender } = render(<ZoneMessages contenu={1}>x</ZoneMessages>);
    defiler(1500);
    scrollTo().mockClear();
    fireEvent.click(bouton() as HTMLElement);
    expect(scrollTo()).toHaveBeenCalledWith({ top: 3000, behavior: "auto" });
    expect(bouton()).toBeNull();
    scrollTo().mockClear();
    rerender(<ZoneMessages contenu={2}>xy</ZoneMessages>);
    expect(scrollTo()).toHaveBeenCalledTimes(1);
  });

  it("revenir manuellement en bas reprend le suivi", () => {
    const { rerender } = render(<ZoneMessages contenu={1}>x</ZoneMessages>);
    defiler(1500);
    expect(bouton()).not.toBeNull();
    defiler(2200);
    expect(bouton()).toBeNull();
    scrollTo().mockClear();
    rerender(<ZoneMessages contenu={2}>xy</ZoneMessages>);
    expect(scrollTo()).toHaveBeenCalledTimes(1);
  });

  it("un nouveau message reprend le suivi même après être remonté", () => {
    const { rerender } = render(<ZoneMessages contenu={1} nouveau={1}>x</ZoneMessages>);
    defiler(1500);
    expect(bouton()).not.toBeNull();
    scrollTo().mockClear();
    rerender(<ZoneMessages contenu={1} nouveau={2}>x</ZoneMessages>);
    expect(scrollTo()).toHaveBeenCalledTimes(1);
  });

  it("le bouton fait au moins 44 px de haut et se nomme « Aller en bas »", () => {
    render(<ZoneMessages contenu={1}>x</ZoneMessages>);
    defiler(1500);
    expect((bouton() as HTMLElement).className).toContain("min-h-touch");
  });

  it("le défilement des écouteurs est retiré au démontage", () => {
    const { unmount } = render(<ZoneMessages contenu={1}>x</ZoneMessages>);
    unmount();
    defiler(1500);
    expect(bouton()).toBeNull();
  });
});

// ---- Flux de bout en bout : annonce unique, aria-live, rendu en direct ------------------------------------

function fluxControle() {
  let ctrl!: ReadableStreamDefaultController<Uint8Array>;
  const flux = new ReadableStream<Uint8Array>({
    start(c) {
      ctrl = c;
    },
  });
  const enc = new TextEncoder();
  const envoyer = (nom: string, donnees: unknown) =>
    act(async () => {
      ctrl.enqueue(enc.encode(`event: ${nom}\ndata: ${JSON.stringify(donnees)}\n\n`));
      await tick(0);
    });
  return {
    flux,
    jeton: (texte: string) => envoyer("jeton", { texte }),
    fin: (extra: Record<string, unknown> = {}) =>
      envoyer("fin", {
        message_id: MSG,
        statut: "ok",
        decision: "cours",
        issue: "ok",
        web_non_consulte: false,
        sujet_sensible: false,
        ...extra,
      }),
    erreur: (code: string) => envoyer("erreur", { type: "panne", code }),
  };
}

async function ouvrirSessionDepuisAccueil(f: ReturnType<typeof fluxControle>) {
  creerSession.mockResolvedValue({ id: A, titre: null, cree_le: "2026-11-13T10:00:00Z" });
  envoyerQuestion.mockResolvedValue(f.flux);
  const accueil = render(<AccueilConnecte />);
  fireEvent.change(screen.getByRole("textbox", { name: "Votre question" }), { target: { value: QUESTION } });
  fireEvent.click(screen.getByRole("button", { name: "Envoyer la question" }));
  await waitFor(() => expect(push).toHaveBeenCalledWith(`/session/${A}`));
  accueil.unmount();
  render(<VueSession sessionId={A} />);
}

const zone = () => screen.getByRole("region", { name: TEXTES_CONVERSATION.zone });
const annoncesFin = () =>
  Array.from(zone().querySelectorAll("p.sr-only")).filter((p) => p.textContent === TEXTES_REPONSE.reponsePrete);

describe("Réponse en direct : rendu Markdown, aria-live et annonce unique de fin", () => {
  it("la zone des Réponses est une région aria-live polite ; chaque message est en aria-live off", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    expect(zone().getAttribute("aria-live")).toBe("polite");
    screen.getAllByRole("article").forEach((a) => expect(a.getAttribute("aria-live")).toBe("off"));
  });

  it("les fragments ne sont jamais annoncés ; « La réponse est prête. » l'est une seule fois, à la fin", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.jeton("## Titre\n\nLe protocole ");
    // Le texte vit dans un message aria-live="off" : aucun fragment n'atteint la région polite.
    const texte = screen.getByText("Le protocole");
    expect(texte.closest("[aria-live]")?.getAttribute("aria-live")).toBe("off");
    await f.jeton("**TCP** est fiable.\n\n```\nSYN\n```");
    expect(annoncesFin()).toHaveLength(0);
    expect(zone().textContent).not.toContain(TEXTES_REPONSE.reponsePrete);
    await f.fin();
    expect(annoncesFin()).toHaveLength(1);
    expect(zone().textContent?.split(TEXTES_REPONSE.reponsePrete)).toHaveLength(2);
    // Aucun autre fragment ne modifie ensuite l'annonce.
    await tick(20);
    expect(annoncesFin()).toHaveLength(1);
    // Rendu Markdown effectif.
    expect(screen.getByRole("heading", { name: "Titre" })).toBeTruthy();
    expect(zone().querySelector("strong")?.textContent).toBe("TCP");
    expect(screen.getByRole("button", { name: TEXTES_REPONSE.copierLeCode })).toBeTruthy();
  });

  it("curseur pendant la génération, retiré à la fin", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.jeton("Début");
    expect(zone().querySelector("[data-curseur]")).not.toBeNull();
    await f.fin();
    expect(zone().querySelector("[data-curseur]")).toBeNull();
  });

  it("panne en cours de flux : pas d'annonce « prête »", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.jeton("Début");
    await f.erreur("FOURNISSEUR_IA_INDISPONIBLE");
    expect(annoncesFin()).toHaveLength(0);
    expect(screen.getByRole("alert")).toBeTruthy();
  });

  it("sans source fiable : seule la mention fixe est annoncée (jamais « La réponse est prête. »)", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.fin({ issue: "AUCUNE_SOURCE_FIABLE", decision: null });
    expect(annoncesFin()).toHaveLength(0);
    const annonces = Array.from(zone().querySelectorAll("p.sr-only")).filter((p) => p.textContent === MESSAGES_ERREURS.AUCUNE_SOURCE_FIABLE);
    expect(annonces).toHaveLength(1);
  });

  it("un envoi déjà terminé au montage n'est pas annoncé", () => {
    const envoi: EnvoiLocal = {
      clientMessageId: "c1",
      question: "Q ?",
      phase: "termine",
      texte: "R",
      fin: { nom: "fin", messageId: MSG, statut: "ok", decision: "cours", issue: "ok", webNonConsulte: false, sujetSensible: false },
      codePanne: null,
      etapes: [],
      sources: null,
      retiree: false,
    };
    render(
      <ZoneMessages>
        <EnvoiEnDirect envoi={envoi} />
      </ZoneMessages>,
    );
    expect(annoncesFin()).toHaveLength(0);
  });

  it("le suivi du défilement accompagne les fragments (zone branchée sur la page de Session)", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    (window.scrollTo as unknown as ReturnType<typeof vi.fn>).mockClear();
    await f.jeton("a");
    await f.jeton("b");
    expect((window.scrollTo as unknown as ReturnType<typeof vi.fn>).mock.calls.length).toBeGreaterThanOrEqual(2);
  });
});

describe("Historique rechargé : même rendu que la Réponse en direct", () => {
  function msg(id: number, role: "utilisateur" | "assistant", contenu: string, statut = "ok"): MessageSession {
    return {
      id: `00000000-0000-4000-8000-${String(id).padStart(12, "0")}`,
      role,
      contenu,
      statut,
      cree_le: "2026-11-13T10:00:00Z",
    } as MessageSession;
  }
  const MARKDOWN = "## Titre\n\nUn **gras**, un [lien](https://exemple.fr), `code`.\n\n- a\n- b\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n```js\nconst x = 1;\n```\n\n[piège](javascript:alert(1)) ![img](https://pirate.test/p.png) <script>1</script>";

  // Story 3.12 : la rangée d'actions (historique) est exclue de la comparaison du rendu du contenu.
  const contenuReponse = (c: ParentNode) => {
    const copie = (c.querySelector('article[aria-label="Réponse de Ragsco"]')!.children[1] as HTMLElement).cloneNode(true) as HTMLElement;
    copie.querySelectorAll('[role="group"][aria-label="Actions sur la réponse"]').forEach((n) => n.remove());
    return copie.innerHTML;
  };

  it("une réponse `ok` rechargée a exactement le rendu de la Réponse terminée en direct", async () => {
    const envoi: EnvoiLocal = {
      clientMessageId: "c1",
      question: "Q ?",
      phase: "termine",
      texte: MARKDOWN,
      fin: { nom: "fin", messageId: MSG, statut: "ok", decision: "cours", issue: "ok", webNonConsulte: false, sujetSensible: false },
      codePanne: null,
      etapes: [],
      sources: null,
      retiree: false,
    };
    const direct = render(
      <ZoneMessages>
        <EnvoiEnDirect envoi={envoi} />
      </ZoneMessages>,
    );
    const htmlDirect = contenuReponse(direct.container);
    direct.unmount();

    listerMessages.mockResolvedValue({ items: [msg(1, "utilisateur", "Q ?"), msg(2, "assistant", MARKDOWN)], next_cursor: null });
    const { container } = render(<VueSession sessionId={A} />);
    await screen.findByRole("heading", { name: "Titre" });
    expect(contenuReponse(container)).toBe(htmlDirect);
    expect(container.querySelectorAll("a")).toHaveLength(1);
    expect(container.querySelectorAll("img, script")).toHaveLength(0);
    expect(container.querySelector("[data-curseur]")).toBeNull();
    expect(container.querySelector(".anim-reponse")).toBeNull();
  });

  it("réponses erreur et interrompue : texte conservé, même rendu ; question en texte brut ; retirée : libellé neutre", async () => {
    listerMessages.mockResolvedValue({
      items: [
        msg(1, "utilisateur", "Question **non rendue** <b>brut</b>"),
        msg(2, "assistant", "Début **interrompu", "interrompue"),
        msg(3, "utilisateur", "Autre ?"),
        msg(4, "assistant", "# Texte conservé\n\nPartiel", "erreur"),
        msg(5, "utilisateur", "Encore ?"),
        msg(6, "assistant", "Texte secret retiré", "retiree"),
      ],
      next_cursor: null,
    });
    const { container } = render(<VueSession sessionId={A} />);
    await screen.findByText(TEXTES_RETRAIT.motifs.contenu_non_conforme); // sans motif : phrase neutre (story 5.8)
    // Question : texte brut, aucun balisage interprété.
    const question = screen.getAllByRole("article", { name: TEXTES_CONVERSATION.vousAvezDemande })[0];
    expect(question.textContent).toBe("Question **non rendue** <b>brut</b>");
    expect(question.querySelector("strong, b")).toBeNull();
    // Interrompue : texte conservé (gras non fermé littéral), erreur : titre rendu.
    expect(screen.getByText("Début **interrompu")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Texte conservé" })).toBeTruthy();
    expect(screen.getByText("Partiel")).toBeTruthy();
    // Retirée : jamais son texte.
    expect(container.textContent).not.toContain("Texte secret retiré");
  });

  it("le tableau d'une réponse rechargée défile dans son bloc", async () => {
    listerMessages.mockResolvedValue({ items: [msg(1, "assistant", "| A | B |\n|---|---|\n| 1 | 2 |")], next_cursor: null });
    render(<VueSession sessionId={A} />);
    const bloc = await screen.findByRole("region", { name: TEXTES_REPONSE.tableau });
    expect(bloc.className).toContain("overflow-x-auto");
  });
});
