import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi } from "@/lib/api/client";
import { MESSAGES_ERREURS, MESSAGE_REPLI, TEXTES_COMPOSITEUR, TEXTES_ENVOI } from "@/lib/messages";
import { TEXTES_ACTIONS, TEXTES_RETRAIT } from "@/lib/messages";
import { definirDelaiAdoption, envoiEnCours, lireEtatEnvoi, reinitialiserEnvoi } from "@/lib/sessions/envoi";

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

import { AccueilConnecte } from "./accueil-connecte";
import { VueSession } from "./vue-session";

const A = "00000000-0000-4000-8000-00000000000a";
const MSG = "00000000-0000-4000-8000-0000000000f1";
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
const QUESTION = "Qu'est-ce que TCP ?";
const TEXTE_NON_CONFORME = TEXTES_RETRAIT.motifs.contenu_non_conforme;

const champ = () => screen.getByRole("textbox", { name: "Votre question" }) as HTMLTextAreaElement;
const bouton = () => screen.getByRole("button", { name: "Envoyer la question" });
const saisir = (v: string) => fireEvent.change(champ(), { target: { value: v } });
const envoyerClic = () => fireEvent.click(bouton());
// Région d'état permanente de l'annonce « Recherche en cours » (les autres régions d'état sont ignorées).
const annonces = () => screen.queryAllByRole("status").filter((e) => e.textContent === TEXTES_ENVOI.rechercheEnCours);
const tick = (ms = 10) => act(() => new Promise<void>((r) => setTimeout(r, ms)));

function differe<T>() {
  let resoudre!: (v: T) => void;
  let rejeter!: (e: unknown) => void;
  const promesse = new Promise<T>((ok, ko) => {
    resoudre = ok;
    rejeter = ko;
  });
  return { promesse, resoudre, rejeter };
}

// Flux SSE pilotable depuis le test.
function fluxControle() {
  let ctrl!: ReadableStreamDefaultController<Uint8Array>;
  const flux = new ReadableStream<Uint8Array>({
    start(c) {
      ctrl = c;
    },
  });
  const enc = new TextEncoder();
  return {
    flux,
    evenement: (nom: string, donnees: unknown) =>
      act(async () => {
        ctrl.enqueue(enc.encode(`event: ${nom}\ndata: ${JSON.stringify(donnees)}\n\n`));
        await tick(0);
      }),
    jeton: (texte: string) =>
      act(async () => {
        ctrl.enqueue(enc.encode(`event: jeton\ndata: ${JSON.stringify({ texte })}\n\n`));
        await tick(0);
      }),
    fermer: () =>
      act(async () => {
        ctrl.close();
        await tick(0);
      }),
    casser: () =>
      act(async () => {
        ctrl.error(new TypeError("réseau coupé"));
        await tick(0);
      }),
  };
}

const fin = (extra: Record<string, unknown> = {}) => ({
  message_id: MSG,
  statut: "ok",
  decision: "cours",
  issue: "ok",
  web_non_consulte: false,
  sujet_sensible: false,
  ...extra,
});

/** Envoie depuis l'Accueil, puis « navigue » : l'Accueil est démonté et la page de Session montée. */
async function ouvrirSessionDepuisAccueil(f: ReturnType<typeof fluxControle>) {
  creerSession.mockResolvedValue({ id: A, titre: null, cree_le: "2026-11-13T10:00:00Z" });
  envoyerQuestion.mockResolvedValue(f.flux);
  const accueil = render(<AccueilConnecte />);
  saisir(QUESTION);
  envoyerClic();
  await waitFor(() => expect(push).toHaveBeenCalledWith(`/session/${A}`));
  accueil.unmount();
  render(<VueSession sessionId={A} />);
}

beforeEach(() => {
  push.mockReset();
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo; // jsdom : défilement non implémenté (3.5b)
  creerSession.mockReset();
  envoyerQuestion.mockReset();
  listerMessages.mockReset();
  reinitialiserEnvoi();
  window.localStorage.clear();
});
afterEach(() => {
  cleanup();
  reinitialiserEnvoi();
  window.localStorage.clear();
});

describe("envoi depuis l'Accueil", () => {
  it("crée une seule Session, envoie avec un UUID, navigue sans recharger ; la bulle est immédiate et le flux continue", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);

    expect(creerSession).toHaveBeenCalledTimes(1);
    expect(envoyerQuestion).toHaveBeenCalledTimes(1);
    const [id, corps, signal] = envoyerQuestion.mock.calls[0] as [string, { client_message_id: string; contenu: string }, AbortSignal];
    expect(id).toBe(A);
    expect(corps.client_message_id).toMatch(UUID);
    expect(corps.contenu).toBe(QUESTION);

    // Bulle de question immédiate, sans rechargement de la conversation (session neuve).
    const articles = screen.getAllByRole("article");
    expect(articles[0].textContent).toBe(QUESTION);
    expect(articles[0].firstElementChild?.className).toMatch(/max-w-\[85%\]/);
    expect(listerMessages).not.toHaveBeenCalled();

    // Le démontage de l'Accueil n'a pas coupé le flux.
    await tick();
    expect(signal.aborted).toBe(false);

    // Trois points et une seule annonce « recherche en cours ».
    expect(screen.getAllByTestId("point-attente")).toHaveLength(3);
    await waitFor(() => expect(annonces()).toHaveLength(1));
    await f.evenement("etape", { etape: "recherche", nb_documents: 2 });
    await f.evenement("etape", { etape: "generation", decision: "cours" });
    expect(annonces()).toHaveLength(1);

    // Jetons ajoutés progressivement, indicateur retiré dès le premier contenu.
    await f.jeton("Le protocole ");
    expect(screen.queryAllByTestId("point-attente")).toHaveLength(0);
    expect(annonces()).toHaveLength(0); // même région, texte retiré
    // Rendu Markdown regroupé (3.5b) : le texte reçu s'affiche au plus tard après le délai de regroupement.
    await waitFor(() => expect(screen.getByText("Le protocole")).toBeTruthy());
    await f.jeton("TCP est fiable.");
    const reponse = screen.getAllByRole("article")[1];
    await waitFor(() => expect(reponse.textContent).toBe("Le protocole TCP est fiable."));
    expect(reponse.getAttribute("aria-label")).toBe("Réponse de Ragsco");

    // Pendant la génération : compositeur modifiable, le bouton Stop remplace le bouton d'envoi (story 3.13).
    saisir("Et UDP ?");
    expect(champ().value).toBe("Et UDP ?");
    expect(screen.queryByRole("button", { name: "Envoyer la question" })).toBeNull();
    expect(screen.getByRole("button", { name: "Arrêter la génération" })).toBeTruthy();

    await f.evenement("fin", fin());
    expect(bouton().getAttribute("aria-disabled")).toBeNull();
    expect(screen.queryAllByTestId("point-attente")).toHaveLength(0);
    expect(screen.queryByRole("alert")).toBeNull();
    // Vidé à l'envoi réussi : le brouillon de l'Accueil n'existe plus.
    expect(window.localStorage.getItem("ragsco:brouillon:accueil")).toBeNull();
  });

  it("l'envoi par la touche Entrée suit le même chemin", async () => {
    creerSession.mockResolvedValue({ id: A, titre: null, cree_le: "" });
    envoyerQuestion.mockResolvedValue(fluxControle().flux);
    render(<AccueilConnecte />);
    saisir("Quelle différence entre TCP et UDP ?");
    fireEvent.keyDown(champ(), { key: "Enter" });
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/session/${A}`));
    expect(envoyerQuestion.mock.calls[0][1].contenu).toBe("Quelle différence entre TCP et UDP ?");
  });

  // Réponse de conversation (story 9.1) : `fin` sans décision, texte préécrit, aucune recherche.
  const SALUTATION = "Bonjour. Posez-moi une question sur vos cours : je vous réponds en citant mes sources.";
  const sansEtapeDeRecherche = () => {
    expect(screen.queryByTestId("etapes-recherche")).toBeNull();
    expect(screen.queryByText(MESSAGES_ERREURS.AUCUNE_SOURCE_FIABLE)).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  };

  it("réponse sans décision en direct : texte affiché et copiable, ni aveu ni étape de recherche", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.evenement("etape", { etape: "analyse" });
    await f.jeton(SALUTATION);
    expect(screen.queryByTestId("etapes-recherche")).toBeNull(); // dès le jeton, avant `fin`
    await f.evenement("fin", fin({ decision: null }));

    await waitFor(() => expect(screen.getAllByRole("article")[1].textContent).toContain(SALUTATION));
    sansEtapeDeRecherche();
    expect(screen.getByRole("button", { name: TEXTES_ACTIONS.copier })).toBeTruthy();
  });

  it("réponse sans décision rechargée (décision et issue nulles) : même texte, ni aveu ni étape de recherche", async () => {
    listerMessages.mockResolvedValue({
      items: [
        { id: "q", role: "utilisateur", contenu: "bonjour", statut: "ok", cree_le: "2026-11-28T10:00:00Z" },
        {
          id: MSG,
          role: "assistant",
          contenu: SALUTATION,
          statut: "ok",
          cree_le: "2026-11-28T10:00:01Z",
          decision: null,
          issue: null,
          web_non_consulte: false,
          sujet_sensible: false,
          sources: [],
        },
      ],
    });
    render(<VueSession sessionId={A} />);
    await waitFor(() => expect(screen.getAllByRole("article")[1].textContent).toContain(SALUTATION));
    sansEtapeDeRecherche();
    expect(screen.getByRole("button", { name: TEXTES_ACTIONS.copier })).toBeTruthy();
  });

  it("échec de création de la Session : aucune navigation, saisie conservée, message du code", async () => {
    creerSession.mockRejectedValue(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    render(<AccueilConnecte />);
    saisir(QUESTION);
    envoyerClic();
    expect((await screen.findByRole("alert")).textContent).toContain(MESSAGES_ERREURS.SERVICE_INDISPONIBLE);
    expect(push).not.toHaveBeenCalled();
    expect(envoyerQuestion).not.toHaveBeenCalled();
    expect(champ().value).toBe(QUESTION);
    saisir(QUESTION + " ?");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("503 FOURNISSEUR_IA_INDISPONIBLE avant le flux : question gardée dans sa bulle, message, « Renvoyer » (même identifiant, même Session)", async () => {
    creerSession.mockResolvedValue({ id: A, titre: null, cree_le: "" });
    envoyerQuestion.mockRejectedValueOnce(new ErreurApi("FOURNISSEUR_IA_INDISPONIBLE", 503));
    const accueil = render(<AccueilConnecte />);
    saisir(QUESTION);
    envoyerClic();
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/session/${A}`));
    accueil.unmount();
    render(<VueSession sessionId={A} />);
    const alerte = await screen.findByRole("alert");
    expect(alerte.textContent).toContain("La réponse n'a pas pu être générée. Votre question est conservée.");
    expect(screen.getAllByRole("article")[0].textContent).toBe(QUESTION);
    expect(alerte.innerHTML).not.toMatch(/red|destructive|danger/); // avertissement sans rouge

    // Renvoi : aucune seconde Session, MÊME client_message_id et même contenu.
    const f = fluxControle();
    envoyerQuestion.mockResolvedValueOnce(f.flux);
    fireEvent.click(screen.getByRole("button", { name: "Renvoyer" }));
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(2));
    expect(creerSession).toHaveBeenCalledTimes(1);
    expect(envoyerQuestion.mock.calls[1][0]).toBe(A);
    expect(envoyerQuestion.mock.calls[1][1]).toEqual(envoyerQuestion.mock.calls[0][1]);
    expect(envoyerQuestion.mock.calls[1][1].contenu).toBe(QUESTION);
    await waitFor(() => expect(screen.queryByRole("button", { name: "Renvoyer" })).toBeNull());
  });

  it("503 IA_CREDIT_EPUISE avant le flux (crédit épuisé) : message honnête, question gardée dans sa bulle, jamais rejoué", async () => {
    creerSession.mockResolvedValue({ id: A, titre: null, cree_le: "" });
    envoyerQuestion.mockRejectedValueOnce(new ErreurApi("IA_CREDIT_EPUISE", 503));
    const accueil = render(<AccueilConnecte />);
    saisir(QUESTION);
    envoyerClic();
    await waitFor(() => expect(push).toHaveBeenCalledWith(`/session/${A}`));
    accueil.unmount();
    render(<VueSession sessionId={A} />);
    const alerte = await screen.findByRole("alert");
    expect(alerte.textContent).toContain("Ragsco est temporairement indisponible. Votre question est conservée, réessayez plus tard.");
    expect(alerte.textContent).not.toContain("La réponse n'a pas pu être générée");
    expect(screen.getAllByRole("article")[0].textContent).toBe(QUESTION); // question conservée
    expect(screen.queryByRole("button", { name: "Renvoyer" })).toBeNull(); // panne durable : l'Étudiant renverra plus tard
    expect(envoyerQuestion).toHaveBeenCalledTimes(1); // aucun rejeu automatique
  });
});

describe("échec avant le flux sur la page de Session", () => {
  it("la bulle provisoire est retirée et la question est remise telle quelle (brouillon conservé)", async () => {
    creerSession.mockResolvedValue({ id: A, titre: null, cree_le: "" });
    const attente = differe<ReadableStream<Uint8Array>>();
    envoyerQuestion.mockReturnValue(attente.promesse);
    const accueil = render(<AccueilConnecte />);
    saisir("  Question avec\nsaut de ligne ");
    envoyerClic();
    await waitFor(() => expect(push).toHaveBeenCalled());
    accueil.unmount();
    render(<VueSession sessionId={A} />);
    expect(screen.getAllByRole("article")).toHaveLength(2); // question + attente
    expect(champ().value).toBe("");

    await act(async () => {
      attente.rejeter(new ErreurApi("REQUETE_INVALIDE", 409));
      await tick(15);
    });
    expect(screen.queryAllByRole("article")).toHaveLength(0);
    expect(champ().value).toBe("  Question avec\nsaut de ligne ");
    expect(window.localStorage.getItem(`ragsco:brouillon:${A}`)).toBe("  Question avec\nsaut de ligne ");
    expect(screen.getByRole("alert").textContent).toContain(MESSAGES_ERREURS.REQUETE_INVALIDE);

    // Renvoi depuis la page : même Session, aucune création.
    const f = fluxControle();
    envoyerQuestion.mockResolvedValue(f.flux);
    envoyerClic();
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(2));
    expect(creerSession).toHaveBeenCalledTimes(1);
    expect(envoyerQuestion.mock.calls[1][0]).toBe(A);
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });

  it("422 QUESTION_TROP_LONGUE : saisie conservée et message du compositeur (une seule fois)", async () => {
    listerMessages.mockResolvedValue({ items: [] });
    envoyerQuestion.mockRejectedValue(new ErreurApi("QUESTION_TROP_LONGUE", 422));
    render(<VueSession sessionId={A} />);
    await waitFor(() => expect(bouton().getAttribute("aria-disabled")).toBe("true"));
    saisir("Une question");
    await waitFor(() => expect(bouton().getAttribute("aria-disabled")).toBeNull());
    envoyerClic();
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe(TEXTES_COMPOSITEUR.trop));
    expect(screen.getAllByText(TEXTES_COMPOSITEUR.trop)).toHaveLength(1);
    expect(champ().value).toBe("Une question");
    expect(screen.queryAllByRole("article")).toHaveLength(0);
  });

  it("401 CONNEXION_EXPIREE : la question est remise, aucun message d'erreur", async () => {
    listerMessages.mockResolvedValue({ items: [] });
    envoyerQuestion.mockRejectedValue(new ErreurApi("CONNEXION_EXPIREE", 401));
    render(<VueSession sessionId={A} />);
    saisir("Une question");
    await waitFor(() => expect(bouton().getAttribute("aria-disabled")).toBeNull());
    envoyerClic();
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalled());
    await tick();
    expect(champ().value).toBe("Une question");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("si l'Étudiant a retapé quelque chose, la question est placée avant sa nouvelle saisie", async () => {
    listerMessages.mockResolvedValue({ items: [] });
    const attente = differe<ReadableStream<Uint8Array>>();
    envoyerQuestion.mockReturnValue(attente.promesse);
    render(<VueSession sessionId={A} />);
    saisir("Première");
    await waitFor(() => expect(bouton().getAttribute("aria-disabled")).toBeNull());
    envoyerClic();
    await waitFor(() => expect(champ().value).toBe(""));
    saisir("Autre idée");
    await act(async () => {
      attente.rejeter(new ErreurApi("REQUETE_INVALIDE", 409));
      await tick(15);
    });
    expect(champ().value).toBe("Première\nAutre idée");
  });
});

describe("envoi depuis une session existante", () => {
  it("n'appelle pas la création de Session et ajoute la question à la suite de l'historique", async () => {
    listerMessages.mockResolvedValue({
      items: [
        { id: "00000000-0000-4000-8000-000000000001", role: "utilisateur", contenu: "Avant", statut: "ok", cree_le: "" },
        { id: "00000000-0000-4000-8000-000000000002", role: "assistant", contenu: "Réponse d'avant", statut: "ok", cree_le: "" },
      ],
    });
    const f = fluxControle();
    envoyerQuestion.mockResolvedValue(f.flux);
    render(<VueSession sessionId={A} />);
    await screen.findByText("Réponse d'avant");
    saisir("Et ensuite ?");
    envoyerClic();
    await waitFor(() => expect(champ().value).toBe(""));
    expect(creerSession).not.toHaveBeenCalled();
    expect(envoyerQuestion.mock.calls[0][0]).toBe(A);
    expect(envoyerQuestion.mock.calls[0][1].contenu).toBe("Et ensuite ?");
    expect(screen.getAllByRole("article").map((a) => a.textContent).slice(0, 3)).toEqual(["Avant", "Réponse d'avant", "Et ensuite ?"]);
    await f.jeton("Ensuite.");
    expect(screen.getAllByRole("article")).toHaveLength(4);
    await f.evenement("fin", fin());
    // Une seconde question s'ajoute sans faire disparaître la première Réponse.
    const f2 = fluxControle();
    envoyerQuestion.mockResolvedValue(f2.flux);
    saisir("Encore ?");
    envoyerClic();
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(2));
    expect(screen.getByText("Ensuite.")).toBeTruthy();
    expect(screen.getAllByRole("article").map((a) => a.textContent)).toContain("Encore ?");
  });

  it("l'envoi est différé pendant la génération (bouton et Entrée sans effet), puis possible à la fin", async () => {
    listerMessages.mockResolvedValue({ items: [] });
    const f = fluxControle();
    envoyerQuestion.mockResolvedValue(f.flux);
    render(<VueSession sessionId={A} />);
    saisir("Première");
    await waitFor(() => expect(bouton().getAttribute("aria-disabled")).toBeNull());
    envoyerClic();
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(1));
    saisir("Seconde");
    expect(champ().disabled).toBe(false);
    // Le bouton Stop remplace l'envoi (story 3.13) : seule la touche Entrée reste sans effet.
    expect(screen.queryByRole("button", { name: "Envoyer la question" })).toBeNull();
    fireEvent.keyDown(champ(), { key: "Enter" });
    await tick();
    expect(envoyerQuestion).toHaveBeenCalledTimes(1);
    expect(champ().value).toBe("Seconde");

    await f.evenement("fin", fin());
    await waitFor(() => expect(bouton().getAttribute("aria-disabled")).toBeNull());
    const f2 = fluxControle();
    envoyerQuestion.mockResolvedValue(f2.flux);
    envoyerClic();
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(2));
  });
});

describe("événements de fin et d'erreur du flux", () => {
  it("AUCUNE_SOURCE_FIABLE : mention fixe, aucun texte de modèle, indicateurs retirés, compositeur actif", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.evenement("etape", { etape: "recherche", nb_documents: 0 });
    await f.evenement("fin", fin({ decision: null, issue: "AUCUNE_SOURCE_FIABLE" }));
    // La mention est affichée et annoncée une fois (paragraphe sr-only de fin de génération, 3.5b).
    expect(screen.getAllByText("Je n'ai trouvé aucune source fiable pour répondre. Essayez de reformuler.")).toHaveLength(2);
    expect(screen.getAllByRole("article")[1].textContent).toBe(MESSAGES_ERREURS.AUCUNE_SOURCE_FIABLE);
    expect(screen.queryAllByTestId("point-attente")).toHaveLength(0);
    expect(screen.queryByRole("complementary")).toBeNull();
    saisir("Autre");
    expect(bouton().getAttribute("aria-disabled")).toBeNull();
  });

  it("sujet_sensible = true : note info sous la Réponse ; false : aucune note", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.jeton("Conseil général.");
    await f.evenement("fin", fin({ sujet_sensible: true }));
    const note = screen.getByRole("complementary", { name: "Information" });
    expect(note.textContent).toBe("Ragsco est une IA et peut se tromper ; elle ne remplace pas un professionnel.");
    expect(note.className).toMatch(/bg-surface/);
    expect(note.querySelector("svg")).toBeTruthy();
  });

  it("sujet_sensible = false : pas de note", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.jeton("Texte.");
    await f.evenement("fin", fin());
    expect(screen.queryByRole("complementary")).toBeNull();
  });

  it.each([
    ["FOURNISSEUR_IA_INDISPONIBLE", "La réponse n'a pas pu être générée. Votre question est conservée."],
    ["RECHERCHE_INDISPONIBLE", "La recherche dans les cours est indisponible. Réessayez dans un instant."],
    ["IA_CREDIT_EPUISE", "Ragsco est temporairement indisponible. Votre question est conservée, réessayez plus tard."],
    ["ERREUR_INTERNE", MESSAGES_ERREURS.ERREUR_INTERNE],
    ["CODE_INCONNU", MESSAGE_REPLI],
  ])("panne %s dans le flux : message par code, avertissement sans rouge, « Renvoyer » sauf crédit épuisé (story 3.13)", async (code, texte) => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.jeton("Début de répon");
    await f.evenement("erreur", { type: "panne", code });
    const alerte = screen.getByRole("alert");
    expect(alerte.textContent).toContain(texte);
    expect(alerte.querySelector("svg")).toBeTruthy();
    expect(alerte.innerHTML).not.toMatch(/red|destructive|danger/);
    expect(screen.getByText("Début de répon")).toBeTruthy(); // texte déjà reçu conservé
    // Un seul bouton principal par zone ; aucun pour le crédit épuisé (panne durable, l'Étudiant renverra plus tard).
    expect(screen.queryAllByRole("button", { name: "Renvoyer" })).toHaveLength(code === "IA_CREDIT_EPUISE" ? 0 : 1);
    expect(screen.queryAllByTestId("point-attente")).toHaveLength(0);
    saisir("Suite");
    expect(bouton().getAttribute("aria-disabled")).toBeNull();
  });

  it("panne avant tout contenu : les points disparaissent, le message s'affiche sous la question", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    expect(screen.getAllByTestId("point-attente")).toHaveLength(3);
    await f.evenement("erreur", { type: "panne", code: "FOURNISSEUR_IA_INDISPONIBLE" });
    expect(screen.queryAllByTestId("point-attente")).toHaveLength(0);
    expect(screen.getAllByRole("article")).toHaveLength(1);
    expect(screen.getByRole("alert").textContent).toContain("Votre question est conservée.");
  });

  it("sources et événements typés sans effet visuel ne cassent pas le lecteur", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.jeton("Texte visible.");
    await f.evenement("sources", { message_id: MSG, cours: [], web: [] });
    await f.evenement("fin", fin());
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText("Texte visible.")).toBeTruthy();
    saisir("Suite");
    expect(bouton().getAttribute("aria-disabled")).toBeNull();
  });

  it("retrait : le texte déjà reçu n'est jamais affiché, bandeau du motif à la place (adapté story 5.8)", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.jeton("Texte à ne pas montrer");
    await waitFor(() => expect(screen.getByText("Texte à ne pas montrer")).toBeTruthy());
    await f.evenement("retrait", { message_id: MSG, motif: "contenu_non_conforme" });
    expect(screen.queryByText("Texte à ne pas montrer")).toBeNull();
    expect(screen.getByText(TEXTE_NON_CONFORME)).toBeTruthy();
    await f.evenement("fin", fin({ statut: "retiree" }));
    expect(screen.queryByText("Texte à ne pas montrer")).toBeNull();
    // Bandeau affiché + annonce unique (paragraphe sr-only : « Réponse retirée. » puis le texte du bandeau).
    expect(screen.getAllByText(TEXTE_NON_CONFORME)).toHaveLength(1);
    expect(screen.getByText(`Réponse retirée. ${TEXTE_NON_CONFORME}`)).toBeTruthy();
  });

  it("fin.statut = retiree seul : bandeau neutre (motif absent)", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.jeton("Secret");
    await f.evenement("fin", fin({ statut: "retiree" }));
    expect(screen.queryByText("Secret")).toBeNull();
    expect(screen.getAllByText(TEXTE_NON_CONFORME).length).toBeGreaterThanOrEqual(1);
  });

  // Story 5.3 (test adapté) : `REFUS_GARDE_FOU` et `RATE_LIMITED` ont leur bandeau dédié (banner-guardrail) au lieu de l'alerte
  // générique ; leurs cas détaillés sont dans `refus-et-limite.test.tsx`. Ici : le lecteur reste intact, le texte du code s'affiche.
  it.each([
    ["REFUS_GARDE_FOU", MESSAGES_ERREURS.REFUS_GARDE_FOU],
    ["RATE_LIMITED", MESSAGES_ERREURS.RATE_LIMITED],
  ])("erreur de type refus %s (flux) : bandeau de garde-fou, lecteur intact", async (code, texte) => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.evenement("erreur", { type: "refus", code, retry_after: 30 });
    expect(screen.getByTestId("banner-guardrail").textContent).toContain(texte);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryAllByTestId("point-attente")).toHaveLength(0);
    saisir("Suite");
    if (code === "REFUS_GARDE_FOU") expect(bouton().getAttribute("aria-disabled")).toBeNull();
    else expect(bouton().getAttribute("aria-disabled")).toBe("true"); // limite par minute : envoi suspendu pendant le décompte
  });

  it.each([
    ["PII_CONFIRMATION_REQUISE", MESSAGES_ERREURS.PII_CONFIRMATION_REQUISE],
  ])("erreur de type refus %s : message par code, lecteur intact", async (code, texte) => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.evenement("erreur", { type: "refus", code, retry_after: 30 });
    expect(screen.getByRole("alert").textContent).toContain(texte);
    expect(screen.queryAllByTestId("point-attente")).toHaveLength(0);
    saisir("Suite");
    expect(bouton().getAttribute("aria-disabled")).toBeNull();
  });

  it("la lecture s'arrête à fin : flux fermé, jetons tardifs ignorés", async () => {
    let annule = false;
    const enc = new TextEncoder();
    const trames =
      'event: jeton\ndata: {"texte":"Utile"}\n\n' +
      `event: fin\ndata: ${JSON.stringify(fin())}\n\n` +
      'event: jeton\ndata: {"texte":" tardif"}\n\n';
    const flux = new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(enc.encode(trames));
      },
      cancel() {
        annule = true;
      },
    });
    creerSession.mockResolvedValue({ id: A, titre: null, cree_le: "" });
    envoyerQuestion.mockResolvedValue(flux);
    const accueil = render(<AccueilConnecte />);
    saisir(QUESTION);
    envoyerClic();
    await waitFor(() => expect(push).toHaveBeenCalled());
    accueil.unmount();
    render(<VueSession sessionId={A} />);
    await screen.findByText("Utile");
    await tick();
    expect(screen.queryByText(/tardif/)).toBeNull();
    expect(annule).toBe(true);
  });

  it("un jeton contenant du HTML est rendu en texte", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.jeton("<script>alert(1)</script><img src=x onerror=alert(1)>");
    expect(document.querySelector("script")).toBeNull();
    expect(document.querySelector("img")).toBeNull();
    expect(screen.getByText(/<script>alert\(1\)<\/script>/)).toBeTruthy();
  });

  it("flux fermé sans fin ni erreur, ou coupure réseau : message de génération impossible", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.jeton("Début");
    await f.fermer();
    // Texte partiel puis coupure : « Réponse interrompue », texte conservé (story 3.13).
    expect(screen.getByRole("alert").textContent).toContain("Le texte reçu est conservé.");
    expect(screen.getByText("Début")).toBeTruthy();
    cleanup();
    reinitialiserEnvoi();

    const g = fluxControle();
    await ouvrirSessionDepuisAccueil(g);
    await g.jeton("Début");
    await g.casser();
    expect(screen.getByRole("alert").textContent).toContain("Le texte reçu est conservé.");
  });

  it("événement inconnu ignoré : le flux se poursuit", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    await f.evenement("nouveau", { x: 1 });
    await f.jeton("Suite");
    expect(screen.getByText("Suite")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("cycle de vie", () => {
  it("le démontage de la page de Session annule le flux (abort) et oublie l'envoi local", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    const signal = envoyerQuestion.mock.calls[0][2] as AbortSignal;
    expect(signal.aborted).toBe(false);
    cleanup();
    await tick();
    expect(signal.aborted).toBe(true);

    // Retour sur la Session : la conversation est relue depuis l'API, sans doublon de l'envoi local.
    listerMessages.mockResolvedValue({ items: [] });
    render(<VueSession sessionId={A} />);
    await waitFor(() => expect(listerMessages).toHaveBeenCalledTimes(1));
    expect(screen.queryAllByRole("article")).toHaveLength(0);
  });

  it("un démontage suivi d'un remontage immédiat (double rendu des effets) ne coupe pas le flux", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    const signal = envoyerQuestion.mock.calls[0][2] as AbortSignal;
    cleanup();
    render(<VueSession sessionId={A} />);
    await tick();
    expect(signal.aborted).toBe(false);
  });

  it("un flux déjà annulé n'applique plus aucun événement", async () => {
    const f = fluxControle();
    await ouvrirSessionDepuisAccueil(f);
    const signal = envoyerQuestion.mock.calls[0][2] as AbortSignal;
    cleanup();
    await tick();
    expect(signal.aborted).toBe(true);
    expect(lireEtatEnvoi().envois).toHaveLength(0);
    expect(lireEtatEnvoi().sessionId).toBeNull();
  });
});

describe("indicateur d'attente", () => {
  it("complément (jsdom n'évalue pas le CSS) : règle CSS fixe sous prefers-reduced-motion, animée sinon", () => {
    const css = readFileSync(resolve(process.cwd(), "src/app/globals.css"), "utf-8");
    const bloc = css.slice(css.indexOf("@utility point-attente"));
    const utilitaire = bloc.slice(0, bloc.indexOf("\n}\n") + 3);
    expect(utilitaire).toMatch(/animation: point-attente/);
    expect(utilitaire).toMatch(/@media \(prefers-reduced-motion: reduce\)\s*\{\s*animation: none/);
  });
});

describe("échecs JSON avant le flux : autres codes", () => {
  it.each([
    [404, "SESSION_INTROUVABLE", MESSAGES_ERREURS.SESSION_INTROUVABLE],
    [409, "REQUETE_INVALIDE", MESSAGES_ERREURS.REQUETE_INVALIDE],
  ])("%i %s : bulle retirée, question remise, message du code", async (statut, code, texte) => {
    listerMessages.mockResolvedValue({ items: [] });
    envoyerQuestion.mockRejectedValue(new ErreurApi(code, statut));
    render(<VueSession sessionId={A} />);
    saisir("Ma question");
    await waitFor(() => expect(bouton().getAttribute("aria-disabled")).toBeNull());
    envoyerClic();
    expect((await screen.findByRole("alert")).textContent).toContain(texte);
    expect(champ().value).toBe("Ma question");
    expect(screen.queryAllByRole("article")).toHaveLength(0);
  });

  it("modifier la saisie efface le message et il ne revient pas", async () => {
    listerMessages.mockResolvedValue({ items: [] });
    envoyerQuestion.mockRejectedValue(new ErreurApi("REQUETE_INVALIDE", 409));
    render(<VueSession sessionId={A} />);
    saisir("Ma question");
    await waitFor(() => expect(bouton().getAttribute("aria-disabled")).toBeNull());
    envoyerClic();
    await screen.findByRole("alert");
    saisir("Ma question modifiée");
    expect(screen.queryByRole("alert")).toBeNull();
    saisir("Ma question modifiée encore");
    await tick(30);
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("envoi refusé, abandon et navigation interrompue", () => {
  it("envois simultanés (Entrée puis bouton du compositeur) : une seule Session, un seul envoi", async () => {
    const creation = differe<{ id: string; titre: null; cree_le: string }>();
    creerSession.mockReturnValue(creation.promesse);
    envoyerQuestion.mockResolvedValue(fluxControle().flux);
    render(<AccueilConnecte />);
    saisir("Autre question");
    fireEvent.keyDown(champ(), { key: "Enter" });
    envoyerClic();
    fireEvent.keyDown(champ(), { key: "Enter" });
    await act(async () => {
      creation.resoudre({ id: A, titre: null, cree_le: "" });
      await tick(0);
    });
    await waitFor(() => expect(push).toHaveBeenCalledTimes(1));
    expect(creerSession).toHaveBeenCalledTimes(1);
    expect(envoyerQuestion).toHaveBeenCalledTimes(1);
  });

  it("navigation interrompue (page de Session jamais montée) : flux annulé, état nettoyé, Session non réutilisée", async () => {
    definirDelaiAdoption(0);
    creerSession.mockResolvedValue({ id: A, titre: null, cree_le: "" });
    envoyerQuestion.mockResolvedValue(fluxControle().flux);
    const accueil = render(<AccueilConnecte />);
    saisir(QUESTION);
    envoyerClic();
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalled());
    const signal = envoyerQuestion.mock.calls[0][2] as AbortSignal;
    accueil.unmount(); // autre lien : la page de Session n'est jamais montée
    await tick(20);
    expect(signal.aborted).toBe(true);
    expect(envoiEnCours()).toBe(false);
    expect(lireEtatEnvoi().sessionEnAttente).toBeNull();

    // Retour à l'Accueil : l'envoi suivant crée une nouvelle Session.
    const B = "00000000-0000-4000-8000-00000000000b";
    creerSession.mockResolvedValue({ id: B, titre: null, cree_le: "" });
    envoyerQuestion.mockResolvedValue(fluxControle().flux);
    render(<AccueilConnecte />);
    saisir("Seconde");
    envoyerClic();
    await waitFor(() => expect(push).toHaveBeenLastCalledWith(`/session/${B}`));
    expect(creerSession).toHaveBeenCalledTimes(2);
  });

  it("flux orphelin d'un envoi précédent : n'empêche pas l'envoi suivant depuis l'Accueil", async () => {
    const B = "00000000-0000-4000-8000-00000000000b";
    creerSession.mockResolvedValueOnce({ id: A, titre: null, cree_le: "" });
    envoyerQuestion.mockResolvedValueOnce(fluxControle().flux);
    const premier = render(<AccueilConnecte />);
    saisir(QUESTION);
    envoyerClic();
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(1));
    premier.unmount();
    creerSession.mockResolvedValueOnce({ id: B, titre: null, cree_le: "" });
    envoyerQuestion.mockResolvedValueOnce(fluxControle().flux);
    render(<AccueilConnecte />);
    saisir("Suivante");
    envoyerClic();
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(2));
    expect(envoyerQuestion.mock.calls[0][2].aborted).toBe(true);
  });

  it("quitter la page de Session abandonne la Session en attente", async () => {
    creerSession.mockResolvedValue({ id: A, titre: null, cree_le: "" });
    envoyerQuestion.mockReturnValue(new Promise(() => {})); // question pas encore acceptée
    const accueil = render(<AccueilConnecte />);
    saisir(QUESTION);
    envoyerClic();
    await waitFor(() => expect(push).toHaveBeenCalled());
    accueil.unmount();
    const vue = render(<VueSession sessionId={A} />);
    expect(lireEtatEnvoi().sessionEnAttente).toBe(A);
    vue.unmount();
    await tick();
    expect(lireEtatEnvoi().sessionEnAttente).toBeNull();
  });

  it("sur une autre Session, un flux en cours désactive le compositeur (état global)", async () => {
    const B = "00000000-0000-4000-8000-00000000000b";
    listerMessages.mockResolvedValue({ items: [] });
    envoyerQuestion.mockResolvedValue(fluxControle().flux);
    render(<VueSession sessionId={A} />);
    saisir("Question A");
    await waitFor(() => expect(bouton().getAttribute("aria-disabled")).toBeNull());
    envoyerClic();
    await waitFor(() => expect(envoiEnCours()).toBe(true));
    render(<VueSession sessionId={B} />);
    // Compositeur global : les deux pages montrent le bouton Stop (story 3.13), aucune n'offre l'envoi.
    await waitFor(() => expect(screen.getAllByRole("button", { name: "Arrêter la génération" })).toHaveLength(2));
    expect(screen.queryByRole("button", { name: "Envoyer la question" })).toBeNull();
  });

  it("envoi refusé (ENVOI_EN_COURS) : retour visible, saisie conservée, sans texte de repli trompeur", async () => {
    listerMessages.mockResolvedValue({ items: [] });
    render(<VueSession sessionId={A} surEnvoyer={() => ({ ok: false, code: "ENVOI_EN_COURS" }) as never} />);
    saisir("Ma question");
    await waitFor(() => expect(bouton().getAttribute("aria-disabled")).toBeNull());
    envoyerClic();
    const alerte = await screen.findByRole("alert");
    expect(alerte.textContent).toContain(MESSAGES_ERREURS.ENVOI_EN_COURS);
    expect(alerte.textContent).not.toContain(MESSAGE_REPLI);
    expect(champ().value).toBe("Ma question");
  });

  it("Accueil démonté pendant la création : rien n'est lancé, la Session créée est réutilisée au prochain envoi", async () => {
    const creation = differe<{ id: string; titre: null; cree_le: string }>();
    creerSession.mockReturnValueOnce(creation.promesse);
    const accueil = render(<AccueilConnecte />);
    saisir(QUESTION);
    envoyerClic();
    await waitFor(() => expect(creerSession).toHaveBeenCalledTimes(1));
    accueil.unmount();
    await act(async () => {
      creation.resoudre({ id: A, titre: null, cree_le: "" });
      await tick(0);
    });
    expect(envoyerQuestion).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
    expect(lireEtatEnvoi().sessionEnAttente).toBe(A);
    envoyerQuestion.mockResolvedValue(fluxControle().flux);
    render(<AccueilConnecte />);
    saisir("Encore");
    envoyerClic();
    await waitFor(() => expect(envoyerQuestion).toHaveBeenCalledTimes(1));
    expect(creerSession).toHaveBeenCalledTimes(1);
    expect(envoyerQuestion.mock.calls[0][0]).toBe(A);
  });
});
