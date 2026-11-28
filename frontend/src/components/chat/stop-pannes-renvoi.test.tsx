import { createRef } from "react";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi, requete } from "@/lib/api/client";
import { MESSAGES_ERREURS, TEXTES_ACCES_REFUSE, TEXTES_PANNES, TEXTES_REVEIL } from "@/lib/messages";

// Story 3.13b : Stop et Échap, pannes avec « Renvoyer », réveil du serveur, hors ligne, écrans dédiés.

const listerMessages = vi.fn();
const creerSession = vi.fn();
const envoyerQuestion = vi.fn();
const regenererReponse = vi.fn();
vi.mock("next/navigation", () => ({ usePathname: () => "/accueil" }));
vi.mock("@/lib/sessions/api", () => ({
  listerMessages: (...a: unknown[]) => listerMessages(...a),
  creerSession: (...a: unknown[]) => creerSession(...a),
  envoyerQuestion: (...a: unknown[]) => envoyerQuestion(...a),
  regenererReponse: (...a: unknown[]) => regenererReponse(...a),
  evaluerMessage: vi.fn(),
}));
const signalerConnexionExpiree = vi.fn();
vi.mock("@/lib/auth/session", () => ({
  signalerConnexionExpiree: (...a: unknown[]) => signalerConnexionExpiree(...a),
  changerDeCompte: vi.fn(),
  // Le champ de saisie lit le profil en cache (longueur maximale d'un message, story 9.4).
  abonnerProfil: () => () => {},
  lireProfilEnCache: () => null,
}));

import { BandeauReveil } from "@/components/bandeau-reveil";
import { Coquille } from "@/components/coquille/coquille";
import { DialogueConfirmation } from "@/components/documents/dialogue-confirmation";
import { reinitialiserCouches, useCouche } from "@/lib/couches";
import type { MessageSession } from "@/lib/sessions/api";
import { DELAIS_RELECTURE_MS } from "@/lib/sessions/conversation";
import { reinitialiserEnvoi } from "@/lib/sessions/envoi";
import { DELAI_REBOND_MS } from "./composer";
import { VueSession } from "./vue-session";

const S = "00000000-0000-4000-8000-00000000000a";
const idm = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const MSG = idm(90);
const QUESTION = "Qu'est-ce que TCP ?";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

const PROFIL = {
  id: "u",
  email: "awa.diallo@example.invalid",
  nom: "Awa Diallo",
  actif: true,
  role: "etudiant" as const,
  mode_affichage: "systeme" as const,
  information_vue: true,
};
const tick = (ms = 10) => act(() => new Promise<void>((r) => setTimeout(r, ms)));
const champ = () => screen.getByRole("textbox", { name: "Votre question" }) as HTMLTextAreaElement;
const envoyerBtn = () => screen.getByRole("button", { name: "Envoyer la question" });
const stopBtn = () => screen.getByRole("button", { name: TEXTES_PANNES.arreter });
/** Le bouton change de rôle après un clic : les clics sont ignorés pendant l'anti-rebond (story 3.13b, patch 1). */
const cliquerStop = async () => {
  await tick(DELAI_REBOND_MS + 50);
  fireEvent.click(stopBtn());
};
const renvoyerBtns = () => screen.queryAllByRole("button", { name: TEXTES_PANNES.renvoyer });

function msg(n: number, role: "utilisateur" | "assistant", contenu: string, extra: Record<string, unknown> = {}): MessageSession {
  return { id: idm(n), role, contenu, statut: "ok", cree_le: "2026-11-14T10:00:00Z", ...extra } as MessageSession;
}

function fluxControle() {
  let ctrl!: ReadableStreamDefaultController<Uint8Array>;
  const flux = new ReadableStream<Uint8Array>({
    start(c) {
      ctrl = c;
    },
  });
  const enc = new TextEncoder();
  const evenement = (nom: string, donnees: unknown) =>
    act(async () => {
      ctrl.enqueue(enc.encode(`event: ${nom}\ndata: ${JSON.stringify(donnees)}\n\n`));
      await tick(0);
    });
  return {
    flux,
    evenement,
    jeton: (texte: string) => evenement("jeton", { texte }),
    fin: (extra: Record<string, unknown> = {}) =>
      evenement("fin", { message_id: MSG, statut: "ok", decision: "cours", issue: "ok", web_non_consulte: false, sujet_sensible: false, ...extra }),
    fermer: () =>
      act(async () => {
        ctrl.close();
        await tick(0);
      }),
  };
}

/** Page de Session ouverte, question envoyée : le flux est ouvert. */
async function envoyerDansVue(f: ReturnType<typeof fluxControle>) {
  listerMessages.mockResolvedValue({ items: [] });
  envoyerQuestion.mockResolvedValueOnce(f.flux);
  render(<VueSession sessionId={S} />);
  fireEvent.change(champ(), { target: { value: QUESTION } });
  await waitFor(() => expect(envoyerBtn().getAttribute("aria-disabled")).toBeNull());
  fireEvent.click(envoyerBtn());
  await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(1));
}

beforeEach(() => {
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  for (const m of [listerMessages, creerSession, envoyerQuestion, regenererReponse, signalerConnexionExpiree]) m.mockReset();
  reinitialiserEnvoi();
  reinitialiserCouches();
  window.localStorage.clear();
});
afterEach(() => {
  cleanup();
  reinitialiserEnvoi();
  reinitialiserCouches();
  window.localStorage.clear();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("bouton Stop", () => {
  it("remplace le bouton d'envoi sans changer de taille, nom « Arrêter la génération », carré plein avec bordure", async () => {
    const f = fluxControle();
    listerMessages.mockResolvedValue({ items: [] });
    render(<VueSession sessionId={S} />);
    await waitFor(() => expect(envoyerBtn()).toBeTruthy());
    const avant = envoyerBtn();
    const classesAvant = avant.className.split(" ");
    envoyerQuestion.mockResolvedValueOnce(f.flux);
    fireEvent.change(champ(), { target: { value: QUESTION } });
    await waitFor(() => expect(avant.getAttribute("aria-disabled")).toBeNull());
    fireEvent.click(avant);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Envoyer la question" })).toBeNull());
    await tick(DELAI_REBOND_MS + 50);
    const stop = stopBtn();
    expect(stop.tagName).toBe("BUTTON");
    expect(stop.getAttribute("type")).toBe("button");
    // Même taille (44 px) : mêmes classes de dimension que le bouton d'envoi ; bordure et carré plein.
    for (const c of classesAvant.filter((x) => /^size-/.test(x))) expect(stop.className).toContain(c);
    expect(stop.className).toContain("size-touch");
    expect(stop.className).toMatch(/\bborder\b/);
    expect(stop.querySelector("svg")?.getAttribute("class")).toContain("fill-current");
    expect(stop.getAttribute("aria-disabled")).toBeNull();
  });

  it("clic : lecture interrompue (AbortController), texte conservé, « Génération interrompue. » et « Régénérer »", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    const signal = envoyerQuestion.mock.calls[0][2] as AbortSignal;
    await f.jeton("Le protocole TCP");
    await waitFor(() => expect(screen.getByText("Le protocole TCP")).toBeTruthy());
    await cliquerStop();
    await tick();
    expect(signal.aborted).toBe(true);
    expect(screen.getByText("Le protocole TCP")).toBeTruthy();
    expect(screen.getByText(TEXTES_PANNES.generationInterrompue)).toBeTruthy();
    expect(screen.getByRole("button", { name: TEXTES_PANNES.regenerer })).toBeTruthy();
    // L'envoi redevient possible ; aucun pouce d'évaluation.
    expect(envoyerBtn()).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Réponse utile" })).toBeNull();
  });

  it("« Régénérer » après un arrêt : la cible est le dernier message relu, la mention disparaît à la nouvelle Réponse", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.jeton("Début");
    await cliquerStop();
    await tick();
    listerMessages.mockResolvedValue({ items: [msg(1, "utilisateur", QUESTION), msg(2, "assistant", "Début", { statut: "interrompue" })] });
    const g = fluxControle();
    regenererReponse.mockResolvedValueOnce(g.flux);
    fireEvent.click(screen.getByRole("button", { name: TEXTES_PANNES.regenerer }));
    await waitFor(() => expect(regenererReponse).toHaveBeenCalledTimes(1));
    expect(regenererReponse.mock.calls[0][1]).toBe(idm(2));
    await g.jeton("Nouvelle réponse.");
    await waitFor(() => expect(screen.getByText("Nouvelle réponse.")).toBeTruthy());
    expect(screen.queryByText("Début")).toBeNull();
    expect(screen.queryByText(TEXTES_PANNES.generationInterrompue)).toBeNull();
  });

  it("un message `interrompue` rechargé : texte et mention, pas de pouces", async () => {
    listerMessages.mockResolvedValue({
      items: [msg(1, "utilisateur", QUESTION), msg(2, "assistant", "Texte reçu avant l'arrêt.", { statut: "interrompue" })],
    });
    render(<VueSession sessionId={S} />);
    expect(await screen.findByText("Texte reçu avant l'arrêt.")).toBeTruthy();
    expect(screen.getByText(TEXTES_PANNES.generationInterrompue)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Réponse utile" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Réponse peu utile" })).toBeNull();
  });
});

describe("Échap (UX-DR66)", () => {
  const echap = () => fireEvent.keyDown(document, { key: "Escape" });

  it("arrête la génération sur ordinateur quand aucune couche n'est ouverte", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.jeton("Texte");
    echap();
    await tick();
    expect(screen.getByText(TEXTES_PANNES.generationInterrompue)).toBeTruthy();
    expect(screen.queryByRole("button", { name: TEXTES_PANNES.arreter })).toBeNull();
  });

  it("sans génération, Échap ne fait rien ; sur pointeur grossier (mobile), il n'arrête pas", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener: () => {}, removeEventListener: () => {} }));
    echap();
    await tick();
    expect(screen.queryByText(TEXTES_PANNES.generationInterrompue)).toBeNull();
    expect(stopBtn()).toBeTruthy();
  });

  it.each(["menu", "feuille", "panneau d'extrait", "tiroir"])("%s ouvert : Échap n'arrête pas la génération", async (nom) => {
    const f = fluxControle();
    await envoyerDansVue(f);
    function Couche() {
      useCouche(true);
      return <div data-testid={nom} />;
    }
    const couche = render(<Couche />);
    echap();
    await tick();
    expect(screen.queryByText(TEXTES_PANNES.generationInterrompue)).toBeNull();
    expect(stopBtn()).toBeTruthy();
    // Couche fermée : Échap arrête la génération.
    couche.unmount();
    echap();
    await tick();
    expect(screen.getByText(TEXTES_PANNES.generationInterrompue)).toBeTruthy();
  });

  it("dialogue ouvert (vraie couche, focus piégé) : Échap ferme le dialogue seulement", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    const surAnnuler = vi.fn();
    const dialogue = render(
      <DialogueConfirmation
        titre="Confirmer"
        texte="Texte"
        libelleAction="Valider"
        declencheur={createRef<HTMLElement>()}
        surConfirmer={() => {}}
        surAnnuler={surAnnuler}
      />,
    );
    echap();
    await tick();
    expect(surAnnuler).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(TEXTES_PANNES.generationInterrompue)).toBeNull();
    expect(stopBtn()).toBeTruthy();
    dialogue.unmount();
    echap();
    await tick();
    expect(screen.getByText(TEXTES_PANNES.generationInterrompue)).toBeTruthy();
  });
});

describe("pannes en cours de flux", () => {
  it.each([
    ["FOURNISSEUR_IA_INDISPONIBLE", "La réponse n'a pas pu être générée. Votre question est conservée."],
    ["RECHERCHE_INDISPONIBLE", "La recherche dans les cours est indisponible. Réessayez dans un instant."],
  ])("%s : message, avertissement sans rouge, un seul « Renvoyer » qui renvoie le même identifiant et le même contenu", async (code, texte) => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.evenement("erreur", { type: "panne", code });
    const alerte = screen.getByRole("alert");
    expect(alerte.textContent).toContain(texte);
    expect(alerte.querySelector("svg")).toBeTruthy();
    expect(alerte.innerHTML).not.toMatch(/red|destructive|danger/);
    expect(renvoyerBtns()).toHaveLength(1);
    expect(renvoyerBtns()[0].className).toContain("bg-accent"); // button-primary
    expect(renvoyerBtns()[0].className).toContain("min-h-touch"); // 44 px

    const g = fluxControle();
    envoyerQuestion.mockResolvedValueOnce(g.flux);
    fireEvent.click(renvoyerBtns()[0]);
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(2));
    expect(envoyerQuestion.mock.calls[1][1]).toEqual(envoyerQuestion.mock.calls[0][1]);
    expect(envoyerQuestion.mock.calls[0][1].client_message_id).toMatch(UUID);
    expect(envoyerQuestion.mock.calls[1][1].contenu).toBe(QUESTION);
    // La même bulle de question (aucune seconde) ; la panne disparaît.
    expect(screen.getAllByRole("article").filter((a) => a.getAttribute("aria-label") === "Votre question")).toHaveLength(1);
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });

  it("IA_CREDIT_EPUISE (crédit du fournisseur épuisé) : message vouvoyé, question gardée dans sa bulle, aucun « Renvoyer »", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.evenement("erreur", { type: "panne", code: "IA_CREDIT_EPUISE" });
    const alerte = screen.getByRole("alert");
    expect(alerte.textContent).toContain(
      "Ragsco est temporairement indisponible. Votre question est conservée, réessayez plus tard.",
    );
    expect(alerte.querySelector("svg")).toBeTruthy();
    expect(alerte.innerHTML).not.toMatch(/red|destructive|danger/);
    expect(renvoyerBtns()).toHaveLength(0);
    const questions = screen.getAllByRole("article").filter((a) => a.getAttribute("aria-label") === "Votre question");
    expect(questions).toHaveLength(1);
    expect(questions[0].textContent).toContain(QUESTION);
    expect(envoyerQuestion).toHaveBeenCalledTimes(1); // jamais rejoué automatiquement
  });

  it("« Renvoyer » utilisable au clavier (Entrée) avec focus visible", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.evenement("erreur", { type: "panne", code: "FOURNISSEUR_IA_INDISPONIBLE" });
    const b = renvoyerBtns()[0];
    expect(b.tagName).toBe("BUTTON");
    expect(b.className).toContain("focus-visible:outline-focus-ring");
    b.focus();
    expect(document.activeElement).toBe(b);
  });

  it("réponse interrompue en cours de flux : texte conservé, « Réponse interrompue », message dédié, « Renvoyer »", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.jeton("Texte partiel");
    await f.fermer(); // coupure sans `fin`
    expect(screen.getByText("Texte partiel")).toBeTruthy();
    expect(screen.getByText(TEXTES_PANNES.reponseInterrompue)).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain(TEXTES_PANNES.reponseInterrompueDetail);
    expect(renvoyerBtns()).toHaveLength(1);
  });

  it("COMPTE_DESACTIVE en flux : écran « Accès refusé », brouillon non rejoué", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.evenement("erreur", { type: "panne", code: "COMPTE_DESACTIVE" });
    expect(screen.getByRole("heading", { name: TEXTES_ACCES_REFUSE.titre })).toBeTruthy();
    expect(envoyerQuestion).toHaveBeenCalledTimes(1);
    expect(renvoyerBtns()).toHaveLength(0);
  });

  it("SESSION_SUPPRIMEE en flux : « Cette session n'existe plus. » et retour à l'Accueil, rien n'est rejoué", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.evenement("erreur", { type: "panne", code: "SESSION_SUPPRIMEE" });
    expect(screen.getByRole("alert").textContent).toBe("Cette session n'existe plus.");
    expect(screen.getByRole("link", { name: "Retour à l'Accueil" }).getAttribute("href")).toBe("/accueil");
    expect(envoyerQuestion).toHaveBeenCalledTimes(1);
    expect(renvoyerBtns()).toHaveLength(0);
  });

  it("CONNEXION_EXPIREE en flux : message et « Se reconnecter » ; question et brouillon conservés", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.jeton("Partiel");
    await f.evenement("erreur", { type: "panne", code: "CONNEXION_EXPIREE" });
    expect(screen.getByRole("alert").textContent).toContain("Votre connexion a expiré. Reconnectez-vous.");
    expect(screen.getByText("Partiel")).toBeTruthy();
    expect(screen.getAllByRole("article")[0].textContent).toBe(QUESTION);
    fireEvent.click(screen.getByRole("button", { name: TEXTES_PANNES.reconnecter }));
    expect(signalerConnexionExpiree).toHaveBeenCalledTimes(1);
    expect(renvoyerBtns()).toHaveLength(0);
    // Le brouillon n'est pas effacé par l'expiration (aucun nettoyage du stockage).
    fireEvent.change(champ(), { target: { value: "Brouillon" } });
    expect(window.localStorage.getItem(`ragsco:brouillon:${S}`)).toBe("Brouillon");
  });

  it("Réponse `erreur` rechargée : message, « Renvoyer » (régénération de la dernière réponse, l'API ne renvoie pas client_message_id)", async () => {
    listerMessages.mockResolvedValue({ items: [msg(1, "utilisateur", QUESTION), msg(2, "assistant", "", { statut: "erreur" })] });
    render(<VueSession sessionId={S} />);
    await screen.findByText(MESSAGES_ERREURS.FLUX_INTERROMPU);
    expect(renvoyerBtns()).toHaveLength(1);
    const g = fluxControle();
    regenererReponse.mockResolvedValueOnce(g.flux);
    fireEvent.click(renvoyerBtns()[0]);
    await waitFor(() => expect(regenererReponse).toHaveBeenCalledTimes(1));
    expect(regenererReponse.mock.calls[0][1]).toBe(idm(2));
    expect(envoyerQuestion).not.toHaveBeenCalled();
  });
});

describe("rejeu d'une Réponse déjà écrite et double envoi", () => {
  it("un seul `jeton` (texte complet), puis `sources`, puis `fin`, sans `etape` : rendu normal", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.jeton("Réponse **déjà** écrite.");
    await f.evenement("sources", { message_id: MSG, cours: [], web: [] });
    await f.fin();
    await waitFor(() => expect(screen.getByText("déjà")).toBeTruthy());
    expect(screen.getByText("déjà").tagName).toBe("STRONG");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("button", { name: "Copier la réponse" })).toBeTruthy(); // rangée d'actions de la Réponse `ok`
    expect(envoyerBtn()).toBeTruthy();
  });

  it("409 REQUETE_INVALIDE (double envoi) : message, rien ne casse, la saisie est conservée", async () => {
    listerMessages.mockResolvedValue({ items: [] });
    envoyerQuestion.mockRejectedValue(new ErreurApi("REQUETE_INVALIDE", 409));
    render(<VueSession sessionId={S} />);
    fireEvent.change(champ(), { target: { value: QUESTION } });
    await waitFor(() => expect(envoyerBtn().getAttribute("aria-disabled")).toBeNull());
    fireEvent.click(envoyerBtn());
    expect((await screen.findByRole("alert")).textContent).toContain(MESSAGES_ERREURS.REQUETE_INVALIDE);
    expect(champ().value).toBe(QUESTION);
    expect(envoyerQuestion).toHaveBeenCalledTimes(1); // 409 : jamais rejoué
    expect(screen.queryByTestId("bandeau-reveil-envoi")).toBeNull();
  });
});

describe("réveil du serveur", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  });
  const avancer = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

  async function ouvrirEtEnvoyer() {
    listerMessages.mockResolvedValue({ items: [] });
    render(<VueSession sessionId={S} />);
    await avancer(0);
    fireEvent.change(champ(), { target: { value: QUESTION } });
    await avancer(0);
    fireEvent.click(envoyerBtn());
    await avancer(0);
  }
  const bandeau = () => screen.queryByTestId("bandeau-reveil-envoi");

  it("sans réponse : pas de bandeau à 7,9 s, bandeau à 8,1 s (au-dessus du compositeur), disparaît à la première réponse", async () => {
    let resoudre!: (f: ReadableStream<Uint8Array>) => void;
    envoyerQuestion.mockReturnValue(new Promise((ok) => (resoudre = ok)));
    await ouvrirEtEnvoyer();
    await avancer(7_900);
    expect(bandeau()).toBeNull();
    await avancer(200);
    expect(bandeau()).toBeTruthy();
    expect(bandeau()?.closest('[role="status"]')).toBeTruthy();
    expect(bandeau()?.textContent).toContain(TEXTES_REVEIL.titre);
    expect(bandeau()?.textContent).toContain(TEXTES_REVEIL.sousTexte);
    expect(bandeau()?.textContent?.toLowerCase()).not.toMatch(/erreur|panne/);
    expect(bandeau()?.parentElement?.nextElementSibling?.tagName).toBe("FORM"); // juste au-dessus du compositeur
    expect(envoyerQuestion).toHaveBeenCalledTimes(1); // une requête encore en attente n'est pas dupliquée
    const f = fluxControle();
    await act(async () => resoudre(f.flux));
    await avancer(0);
    expect(bandeau()).toBeNull();
  });

  it("serveur en veille : rejeu toutes les 3 s avec le MÊME client_message_id et le même contenu, jusqu'à 90 s", async () => {
    envoyerQuestion.mockRejectedValue(new ErreurApi("SERVICE_INDISPONIBLE", 0));
    await ouvrirEtEnvoyer();
    expect(envoyerQuestion).toHaveBeenCalledTimes(1);
    await avancer(2_900);
    expect(envoyerQuestion).toHaveBeenCalledTimes(1);
    await avancer(200); // 3,1 s
    expect(envoyerQuestion).toHaveBeenCalledTimes(2);
    await avancer(3_000); // 6,1 s
    expect(envoyerQuestion).toHaveBeenCalledTimes(3);
    expect(bandeau()).toBeNull(); // 6,1 s : pas encore de bandeau
    await avancer(2_000); // 8,1 s
    expect(bandeau()).toBeTruthy();
    // Brouillon : la question reste visible (bulle) ; chaque essai porte le même identifiant et le même contenu.
    const corps = envoyerQuestion.mock.calls.map((c) => c[1]);
    expect(new Set(corps.map((c) => c.client_message_id)).size).toBe(1);
    expect(new Set(corps.map((c) => c.contenu))).toEqual(new Set([QUESTION]));
    await avancer(81_000); // 89,1 s
    expect(bandeau()).toBeTruthy();
    const essais = envoyerQuestion.mock.calls.length;
    expect(essais).toBeGreaterThanOrEqual(29);
    expect(essais).toBeLessThanOrEqual(31);
    // Passé 90 s : plus de rejeu, bandeau retiré, message d'indisponibilité et « Renvoyer ».
    await avancer(2_000);
    expect(bandeau()).toBeNull();
    expect(screen.getByRole("alert").textContent).toContain("Le service est momentanément indisponible. Réessayez dans un instant.");
    expect(renvoyerBtns()).toHaveLength(1);
    const apres = envoyerQuestion.mock.calls.length;
    await avancer(10_000);
    expect(envoyerQuestion.mock.calls.length).toBe(apres);
    // « Renvoyer » repart avec le même identifiant.
    const f = fluxControle();
    envoyerQuestion.mockReset();
    envoyerQuestion.mockResolvedValue(f.flux);
    fireEvent.click(renvoyerBtns()[0]);
    await avancer(0);
    expect(envoyerQuestion).toHaveBeenCalledTimes(1);
    expect(envoyerQuestion.mock.calls[0][1].client_message_id).toBe(corps[0].client_message_id);
  });

  it("une requête restée sans réponse jusqu'à 90 s est abandonnée : « Le service est momentanément indisponible. » et « Renvoyer »", async () => {
    envoyerQuestion.mockReturnValue(new Promise(() => {}));
    await ouvrirEtEnvoyer();
    await avancer(89_000);
    expect(bandeau()).toBeTruthy();
    await avancer(1_500);
    expect(bandeau()).toBeNull();
    expect(screen.getByRole("alert").textContent).toContain(MESSAGES_ERREURS.SERVICE_INDISPONIBLE);
    expect(renvoyerBtns()).toHaveLength(1);
  });

  it("AUTH_INDISPONIBLE est traité comme SERVICE_INDISPONIBLE (rejeu) ; 429 RATE_LIMITED n'est jamais rejoué", async () => {
    envoyerQuestion.mockRejectedValueOnce(new ErreurApi("AUTH_INDISPONIBLE", 503)).mockResolvedValue(fluxControle().flux);
    await ouvrirEtEnvoyer();
    await avancer(3_100);
    expect(envoyerQuestion).toHaveBeenCalledTimes(2);
    cleanup();
    reinitialiserEnvoi();
    envoyerQuestion.mockReset();
    envoyerQuestion.mockRejectedValue(new ErreurApi("RATE_LIMITED", 429, 30));
    await ouvrirEtEnvoyer();
    await avancer(20_000);
    expect(envoyerQuestion).toHaveBeenCalledTimes(1);
  });
});

describe("hors ligne", () => {
  const regler = (enLigne: boolean) => {
    Object.defineProperty(window.navigator, "onLine", { configurable: true, value: enLigne });
    window.dispatchEvent(new Event(enLigne ? "online" : "offline"));
  };
  afterEach(() => {
    Object.defineProperty(window.navigator, "onLine", { configurable: true, value: true });
  });

  it("bandeau « Vous êtes hors ligne. » (icône, role=status), envoi désactivé, brouillon conservé, réactivé au retour", async () => {
    listerMessages.mockResolvedValue({ items: [] });
    render(<VueSession sessionId={S} />);
    fireEvent.change(champ(), { target: { value: QUESTION } });
    await waitFor(() => expect(envoyerBtn().getAttribute("aria-disabled")).toBeNull());
    act(() => regler(false));
    const bandeau = screen.getByText(TEXTES_PANNES.horsLigne);
    expect(bandeau.closest('[role="status"]')).toBeTruthy();
    expect(bandeau.querySelector("svg")).toBeTruthy();
    expect(envoyerBtn().getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(envoyerBtn());
    fireEvent.keyDown(champ(), { key: "Enter" });
    await tick();
    expect(envoyerQuestion).not.toHaveBeenCalled();
    expect(champ().value).toBe(QUESTION);
    expect(window.localStorage.getItem(`ragsco:brouillon:${S}`)).toBe(QUESTION);
    act(() => regler(true));
    expect(screen.queryByText(TEXTES_PANNES.horsLigne)).toBeNull();
    expect(envoyerBtn().getAttribute("aria-disabled")).toBeNull();
  });

  it("démarre hors ligne (navigator.onLine faux) ; une coupure en plein flux suit la règle de la réponse interrompue", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.jeton("Partiel");
    act(() => regler(false));
    await f.fermer(); // coupure du flux
    expect(screen.getByText(TEXTES_PANNES.horsLigne)).toBeTruthy();
    expect(screen.getByText(TEXTES_PANNES.reponseInterrompue)).toBeTruthy();
    expect(screen.getByText("Partiel")).toBeTruthy();
    expect(renvoyerBtns()).toHaveLength(1);
  });
});

// ---------------------------------------------------------------------------------------------------------------
// Patches de relecture 3.13b
// ---------------------------------------------------------------------------------------------------------------

const SRC = {
  id: "00000000-0000-4000-8000-000000000201",
  ordre: 1,
  type: "cours",
  titre: "Réseaux_informatiques.pdf",
  page_ou_section: "p. 12",
  extrait: "Extrait.",
  partiel: false,
  matiere: "Réseaux",
};
const AVEC_SOURCE = [
  msg(1, "utilisateur", "Q0 ?"),
  msg(2, "assistant", "Réponse ancienne [1].", { issue: "ok", sources: [SRC] }),
];

/** Fenêtre large (panneau poussé) et pointeur fin (ordinateur) : Échap peut arrêter la génération. */
function ecranOrdinateur() {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: (requete: string) => {
      const min = /min-width:\s*(\d+)px/.exec(requete);
      const matches = requete.includes("pointer: fine") ? true : min ? 1000 >= Number(min[1]) : false;
      return { matches, media: requete, addEventListener: () => {}, removeEventListener: () => {} };
    },
  });
}

describe("anti-rebond du bouton Envoyer / Stop (double clic)", () => {
  it("envoi puis second clic rapproché : le Stop ne s'active pas ; après le délai, il s'active", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    const stop = stopBtn();
    expect(stop.getAttribute("aria-disabled")).toBe("true"); // occupé
    fireEvent.click(stop); // second clic du double clic
    await tick(20);
    expect(screen.queryByText(TEXTES_PANNES.generationInterrompue)).toBeNull();
    expect(stopBtn()).toBeTruthy();
    await cliquerStop();
    await tick();
    expect(screen.getByText(TEXTES_PANNES.generationInterrompue)).toBeTruthy();
  });

  it("Stop puis second clic rapproché : aucun envoi ne part ; le bouton d'envoi reste occupé puis se libère", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await cliquerStop();
    await tick(20);
    fireEvent.change(champ(), { target: { value: "Autre question" } });
    const envoi = envoyerBtn();
    expect(envoi.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(envoi); // second clic du double clic
    await tick(20);
    expect(envoyerQuestion).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(envoyerBtn().getAttribute("aria-disabled")).toBeNull());
  });
});

describe("Échap : IME et couches réelles", () => {
  beforeEach(ecranOrdinateur);
  const echap = (init: KeyboardEventInit = {}) => fireEvent.keyDown(document, { key: "Escape", ...init });

  it("composition IME (isComposing ou keyCode 229) : Échap n'arrête pas la génération", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    echap({ isComposing: true });
    echap({ keyCode: 229 });
    await tick();
    expect(screen.queryByText(TEXTES_PANNES.generationInterrompue)).toBeNull();
    echap();
    await tick();
    expect(screen.getByText(TEXTES_PANNES.generationInterrompue)).toBeTruthy();
  });

  it("panneau d'extrait RÉEL ouvert : le premier Échap le ferme, le suivant arrête la génération", async () => {
    listerMessages.mockResolvedValue({ items: AVEC_SOURCE });
    const f = fluxControle();
    envoyerQuestion.mockResolvedValueOnce(f.flux);
    render(<VueSession sessionId={S} />);
    await screen.findByText(/Réponse ancienne/);
    fireEvent.change(champ(), { target: { value: QUESTION } });
    await waitFor(() => expect(envoyerBtn().getAttribute("aria-disabled")).toBeNull());
    fireEvent.click(envoyerBtn());
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getAllByRole("button", { name: /^Source 1 :/ })[0]);
    expect(screen.getByRole("dialog")).toBeTruthy();
    echap();
    await tick();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByText(TEXTES_PANNES.generationInterrompue)).toBeNull();
    echap();
    await tick();
    expect(screen.getByText(TEXTES_PANNES.generationInterrompue)).toBeTruthy();
  });

  it("tiroir de la Coquille RÉEL ouvert : Échap le ferme sans arrêter la génération", async () => {
    listerMessages.mockResolvedValue({ items: [] });
    const f = fluxControle();
    envoyerQuestion.mockResolvedValueOnce(f.flux);
    render(
      <Coquille profil={PROFIL}>
        <VueSession sessionId={S} />
      </Coquille>,
    );
    fireEvent.change(champ(), { target: { value: QUESTION } });
    await waitFor(() => expect(envoyerBtn().getAttribute("aria-disabled")).toBeNull());
    fireEvent.click(envoyerBtn());
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("button", { name: "Ouvrir le menu" }));
    expect(screen.getByRole("dialog")).toBeTruthy();
    echap();
    await tick();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByText(TEXTES_PANNES.generationInterrompue)).toBeNull();
    echap();
    await tick();
    expect(screen.getByText(TEXTES_PANNES.generationInterrompue)).toBeTruthy();
  });

  it("menu du profil RÉEL ouvert : Échap (focus dans le menu ou ailleurs) n'arrête pas la génération", async () => {
    listerMessages.mockResolvedValue({ items: [] });
    envoyerQuestion.mockResolvedValueOnce(fluxControle().flux);
    render(
      <Coquille profil={PROFIL}>
        <VueSession sessionId={S} />
      </Coquille>,
    );
    fireEvent.change(champ(), { target: { value: QUESTION } });
    await waitFor(() => expect(envoyerBtn().getAttribute("aria-disabled")).toBeNull());
    fireEvent.click(envoyerBtn());
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(1));
    const barre = within(screen.getByTestId("barre-laterale"));
    fireEvent.click(barre.getByRole("button", { name: /^Menu du profil/ }));
    expect(barre.getByRole("menu")).toBeTruthy();
    echap(); // focus hors du menu : une couche est ouverte, la génération continue
    await tick();
    expect(screen.queryByText(TEXTES_PANNES.generationInterrompue)).toBeNull();
    fireEvent.keyDown(barre.getAllByRole("menuitem")[0], { key: "Escape" }); // dans le menu : il se ferme seul
    await tick();
    expect(barre.queryByRole("menu")).toBeNull();
    expect(screen.queryByText(TEXTES_PANNES.generationInterrompue)).toBeNull();
    echap();
    await tick();
    expect(screen.getByText(TEXTES_PANNES.generationInterrompue)).toBeTruthy();
  });

  it("panneau PUIS dialogue : le dialogue, plus récent, se ferme seul au premier Échap, le panneau au suivant", async () => {
    listerMessages.mockResolvedValue({ items: AVEC_SOURCE });
    render(<VueSession sessionId={S} />);
    await screen.findByText(/Réponse ancienne/);
    fireEvent.click(screen.getAllByRole("button", { name: /^Source 1 :/ })[0]);
    expect(screen.getByRole("dialog")).toBeTruthy(); // panneau (role=dialog)
    const surAnnuler = vi.fn();
    const dialogue = render(
      <DialogueConfirmation titre="Confirmer" texte="Texte" libelleAction="Valider" declencheur={createRef<HTMLElement>()} surConfirmer={() => {}} surAnnuler={() => (surAnnuler(), dialogue.unmount())} />,
    );
    echap();
    await tick();
    expect(surAnnuler).toHaveBeenCalledTimes(1); // le dialogue se ferme sur cet événement
    expect(screen.getAllByRole("dialog")).toHaveLength(1); // le panneau reste ouvert (même événement, couche plus ancienne)
    echap();
    await tick();
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("409 et 401 au renvoi ou au rejeu", () => {
  it("409 après « Renvoyer » : l'état de panne et la bulle sont gardés, message neutre, conversation relue", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.evenement("erreur", { type: "panne", code: "FOURNISSEUR_IA_INDISPONIBLE" });
    envoyerQuestion.mockRejectedValueOnce(new ErreurApi("REQUETE_INVALIDE", 409));
    listerMessages.mockResolvedValue({ items: [msg(1, "utilisateur", QUESTION)] }); // pas encore de Réponse
    fireEvent.click(renvoyerBtns()[0]);
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("Votre question est déjà en cours de traitement. Réessayez dans un instant."));
    expect(screen.getAllByRole("article")[0].textContent).toBe(QUESTION); // bulle gardée
    expect(champ().value).toBe(""); // question non remise dans le compositeur
    expect(renvoyerBtns()).toHaveLength(1); // toujours renvoyable
    await waitFor(() => expect(listerMessages.mock.calls.length).toBeGreaterThan(1)); // relecture
    // Le serveur a fini la Réponse : l'historique relu remplace l'envoi local.
    listerMessages.mockResolvedValue({ items: [msg(1, "utilisateur", QUESTION), msg(2, "assistant", "Réponse du serveur.")] });
    await waitFor(() => expect(screen.getByText("Réponse du serveur.")).toBeTruthy(), { timeout: 5000 });
    expect(screen.getAllByRole("article").filter((a) => a.getAttribute("aria-label") === "Votre question")).toHaveLength(1);
  });

  it("401 après « Renvoyer » : zone « Se reconnecter » (jamais de redirection silencieuse), 4e argument sansEcran", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.evenement("erreur", { type: "panne", code: "RECHERCHE_INDISPONIBLE" });
    envoyerQuestion.mockRejectedValueOnce(new ErreurApi("CONNEXION_EXPIREE", 401));
    fireEvent.click(renvoyerBtns()[0]);
    await waitFor(() => expect(screen.getByRole("button", { name: TEXTES_PANNES.reconnecter })).toBeTruthy());
    expect(envoyerQuestion.mock.calls[1][3]).toEqual({ sansEcran: true });
    expect(screen.getByRole("alert").textContent).toContain("Votre connexion a expiré. Reconnectez-vous.");
    expect(screen.getAllByRole("article")[0].textContent).toBe(QUESTION);
    expect(champ().value).toBe("");
    expect(renvoyerBtns()).toHaveLength(0);
  });
});

describe("rejeu automatique : arrêt, 409, 401", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "Date"] });
  });
  const avancer = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
  async function ouvrirEtEnvoyer() {
    listerMessages.mockResolvedValue({ items: [] });
    render(<VueSession sessionId={S} />);
    await avancer(0);
    fireEvent.change(champ(), { target: { value: QUESTION } });
    await avancer(0);
    fireEvent.click(envoyerBtn());
    await avancer(0);
  }

  it("Stop pendant la pause entre deux rejeux : sortie aussitôt, plus aucun essai, « Renvoyer »", async () => {
    envoyerQuestion.mockRejectedValue(new ErreurApi("SERVICE_INDISPONIBLE", 0));
    await ouvrirEtEnvoyer();
    await avancer(DELAI_REBOND_MS + 50);
    expect(envoyerQuestion).toHaveBeenCalledTimes(1);
    fireEvent.click(stopBtn()); // en pause avant le rejeu de 3 s
    await avancer(0);
    expect(screen.getByText(TEXTES_PANNES.generationInterrompue)).toBeTruthy();
    await avancer(10_000);
    expect(envoyerQuestion).toHaveBeenCalledTimes(1);
    expect(renvoyerBtns()).toHaveLength(1); // rien n'avait été accepté : « Renvoyer », pas « Régénérer »
  });

  it("Stop pendant le réveil du serveur (bandeau affiché) : le bandeau disparaît, la requête est annulée", async () => {
    envoyerQuestion.mockReturnValue(new Promise(() => {}));
    await ouvrirEtEnvoyer();
    await avancer(8_100);
    expect(screen.queryByTestId("bandeau-reveil-envoi")).toBeTruthy();
    const signal = envoyerQuestion.mock.calls[0][2] as AbortSignal;
    fireEvent.click(stopBtn());
    await avancer(0);
    expect(signal.aborted).toBe(true);
    expect(screen.queryByTestId("bandeau-reveil-envoi")).toBeNull();
    expect(screen.getByText(TEXTES_PANNES.generationInterrompue)).toBeTruthy();
  });

  it("409 au rejeu (la première réponse s'était perdue) : état de panne gardé, message neutre, question non remise", async () => {
    envoyerQuestion.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 0)).mockRejectedValue(new ErreurApi("REQUETE_INVALIDE", 409));
    await ouvrirEtEnvoyer();
    await avancer(3_100);
    expect(envoyerQuestion).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("alert").textContent).toContain("Votre question est déjà en cours de traitement.");
    expect(screen.getAllByRole("article")[0].textContent).toBe(QUESTION);
    expect(champ().value).toBe("");
    expect(renvoyerBtns()).toHaveLength(1);
  });

  it("401 au rejeu : zone « Se reconnecter » plutôt qu'une redirection silencieuse", async () => {
    envoyerQuestion.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 0)).mockRejectedValue(new ErreurApi("CONNEXION_EXPIREE", 401));
    await ouvrirEtEnvoyer();
    await avancer(3_100);
    expect(envoyerQuestion.mock.calls[1][3]).toEqual({ sansEcran: true });
    expect(screen.getByRole("button", { name: TEXTES_PANNES.reconnecter })).toBeTruthy();
    expect(champ().value).toBe("");
  });

  it("hors ligne prime sur le réveil : un seul bandeau d'attente ; pas de doublon avec le bandeau global de la story 1.3", async () => {
    // fetch suspendu mais annulable (la requête lente se termine quand son signal est annulé).
    vi.stubGlobal(
      "fetch",
      vi.fn((_u: unknown, init?: RequestInit) => new Promise((_ok, ko) => init?.signal?.addEventListener("abort", () => ko(new TypeError("annulé"))))),
    );
    envoyerQuestion.mockReturnValue(new Promise(() => {}));
    const global = render(<BandeauReveil />);
    const lente = new AbortController();
    void requete("/api/v1/me", { signal: lente.signal }).catch(() => undefined); // requête lente : le bandeau global passe en « réveil » à 8 s
    await ouvrirEtEnvoyer();
    await avancer(8_100);
    expect(screen.getAllByText(TEXTES_REVEIL.titre)).toHaveLength(1); // le bandeau global seulement
    expect(screen.queryByTestId("bandeau-reveil-envoi")).toBeNull();
    global.unmount();
    lente.abort(); // la requête lente se termine : le bandeau global est inutile
    await avancer(0);
    expect(screen.getAllByText(TEXTES_REVEIL.titre)).toHaveLength(1); // plus de bandeau global : celui de l'envoi
    Object.defineProperty(window.navigator, "onLine", { configurable: true, value: false });
    act(() => void window.dispatchEvent(new Event("offline")));
    expect(screen.queryByText(TEXTES_REVEIL.titre)).toBeNull(); // hors ligne prioritaire
    expect(screen.getByText(TEXTES_PANNES.horsLigne)).toBeTruthy();
    Object.defineProperty(window.navigator, "onLine", { configurable: true, value: true });
  });

  it("régions d'état permanentes : le même nœud role=status reçoit le bandeau de réveil, puis le bandeau hors ligne", async () => {
    envoyerQuestion.mockReturnValue(new Promise(() => {}));
    await ouvrirEtEnvoyer();
    const zoneReveil = document.querySelector("form")?.parentElement?.querySelector(':scope > [role="status"]') as HTMLElement;
    expect(zoneReveil.textContent).toBe("");
    await avancer(8_100);
    expect(zoneReveil.textContent).toContain(TEXTES_REVEIL.titre); // même nœud, texte changé
    expect(zoneReveil.isConnected).toBe(true);
    const zoneHorsLigne = document.querySelector('form > [role="status"]') as HTMLElement;
    expect(zoneHorsLigne.textContent).toBe("");
    Object.defineProperty(window.navigator, "onLine", { configurable: true, value: false });
    act(() => void window.dispatchEvent(new Event("offline")));
    expect(zoneHorsLigne.isConnected).toBe(true);
    expect(zoneHorsLigne.textContent).toContain(TEXTES_PANNES.horsLigne);
    Object.defineProperty(window.navigator, "onLine", { configurable: true, value: true });
  });
});

describe("Renvoyer hors ligne", () => {
  it("désactivé (aria-disabled) avec son message ; réactivé au retour de la connexion", async () => {
    const f = fluxControle();
    await envoyerDansVue(f);
    await f.evenement("erreur", { type: "panne", code: "FOURNISSEUR_IA_INDISPONIBLE" });
    Object.defineProperty(window.navigator, "onLine", { configurable: true, value: false });
    act(() => void window.dispatchEvent(new Event("offline")));
    const b = renvoyerBtns()[0];
    expect(b.getAttribute("aria-disabled")).toBe("true");
    expect(screen.getByText(TEXTES_PANNES.renvoyerHorsLigne)).toBeTruthy();
    fireEvent.click(b);
    await tick(20);
    expect(envoyerQuestion).toHaveBeenCalledTimes(1);
    Object.defineProperty(window.navigator, "onLine", { configurable: true, value: true });
    act(() => void window.dispatchEvent(new Event("online")));
    expect(renvoyerBtns()[0].getAttribute("aria-disabled")).toBeNull();
    expect(screen.queryByText(TEXTES_PANNES.renvoyerHorsLigne)).toBeNull();
    envoyerQuestion.mockResolvedValueOnce(fluxControle().flux);
    fireEvent.click(renvoyerBtns()[0]);
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(2));
  });
});

describe("régénération arrêtée et « Régénérer » après un arrêt", () => {
  it("Stop pendant une régénération : l'ancienne Réponse reste, le texte partiel n'est pas affiché à côté, « Régénérer » proposé ; relecture : partiel adopté, ancienne masquée", async () => {
    listerMessages.mockResolvedValue({ items: [msg(1, "utilisateur", "Q ?"), msg(2, "assistant", "Réponse ancienne.")] });
    render(<VueSession sessionId={S} />);
    await screen.findByText("Réponse ancienne.");
    const g = fluxControle();
    regenererReponse.mockResolvedValueOnce(g.flux);
    fireEvent.click(screen.getByRole("button", { name: "Régénérer la réponse" }));
    await waitFor(() => expect(regenererReponse).toHaveBeenCalledTimes(1));
    await g.jeton("Début de la nouvelle");
    // Pendant la génération la nouvelle remplace visuellement l'ancienne (comportement 3.12) ; l'arrêt la rétablit.
    await cliquerStop();
    await tick();
    expect(screen.getByText("Réponse ancienne.")).toBeTruthy();
    expect(screen.queryByText("Début de la nouvelle")).toBeNull();
    expect(screen.getByText(TEXTES_PANNES.generationInterrompue)).toBeTruthy();
    expect(screen.getByRole("button", { name: TEXTES_PANNES.regenerer })).toBeTruthy();
    // Le serveur a finalisé la Réponse `interrompue` et masqué l'ancienne : la relecture l'affiche.
    listerMessages.mockResolvedValue({
      items: [msg(1, "utilisateur", "Q ?"), msg(3, "assistant", "Début de la nouvelle", { statut: "interrompue" })],
    });
    await waitFor(() => expect(screen.getByText("Début de la nouvelle")).toBeTruthy(), { timeout: 5000 });
    expect(screen.queryByText("Réponse ancienne.")).toBeNull();
    expect(screen.getByText(TEXTES_PANNES.generationInterrompue)).toBeTruthy();
  });

  it("changement de Session pendant les relectures de « Régénérer » : plus de relecture ni de régénération", async () => {
    DELAIS_RELECTURE_MS.splice(0, DELAIS_RELECTURE_MS.length, 15, 15, 15);
    try {
      const f = fluxControle();
      await envoyerDansVue(f);
      await f.jeton("Début");
      await cliquerStop();
      await tick();
      listerMessages.mockReset();
      listerMessages.mockResolvedValue({ items: [msg(1, "utilisateur", QUESTION)] }); // jamais de Réponse : les relectures s'enchaînent
      fireEvent.click(screen.getByRole("button", { name: TEXTES_PANNES.regenerer }));
      await tick(5);
      expect(listerMessages.mock.calls.length).toBeGreaterThanOrEqual(1);
      cleanup(); // la page de Session est démontée (changement de Session)
      const appels = listerMessages.mock.calls.length;
      await tick(120);
      expect(listerMessages.mock.calls.length).toBe(appels);
      expect(regenererReponse).not.toHaveBeenCalled();
    } finally {
      DELAIS_RELECTURE_MS.splice(0, DELAIS_RELECTURE_MS.length, 1000, 3000, 6000);
    }
  });
});

describe("une seule action principale par cible (historique)", () => {
  it("A ok puis B erreur : « Renvoyer » seul (pas d'icône « Régénérer » en plus), copier et pouces de A conservés", async () => {
    listerMessages.mockResolvedValue({
      items: [msg(1, "utilisateur", "Q ?"), msg(2, "assistant", "Réponse A."), msg(3, "assistant", "", { statut: "erreur" })],
    });
    render(<VueSession sessionId={S} />);
    await screen.findByText("Réponse A.");
    expect(renvoyerBtns()).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Régénérer la réponse" })).toBeNull();
    expect(screen.getByRole("button", { name: "Copier la réponse" })).toBeTruthy();
  });

  it("Réponse erreur seule : « Renvoyer » sans « Régénérer » ; interrompue : « Régénérer » seul (pas de Renvoyer)", async () => {
    listerMessages.mockResolvedValue({ items: [msg(1, "utilisateur", "Q ?"), msg(2, "assistant", "", { statut: "erreur" })] });
    render(<VueSession sessionId={S} />);
    await screen.findByText(MESSAGES_ERREURS.FLUX_INTERROMPU);
    expect(renvoyerBtns()).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Régénérer la réponse" })).toBeNull();
    cleanup();
    listerMessages.mockResolvedValue({ items: [msg(1, "utilisateur", "Q ?"), msg(2, "assistant", "Partiel", { statut: "interrompue" })] });
    render(<VueSession sessionId={S} />);
    await screen.findByText("Partiel");
    expect(renvoyerBtns()).toHaveLength(0);
    expect(screen.getByRole("button", { name: "Régénérer la réponse" })).toBeTruthy();
  });
});
