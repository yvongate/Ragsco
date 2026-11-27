import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MESSAGES_ERREURS, TEXTES_ETAPES, TEXTES_REPONSE, TEXTES_SOURCES } from "@/lib/messages";
import * as tousLesTextes from "@/lib/messages";
import { definirDelaiAdoption, reinitialiserEnvoi } from "@/lib/sessions/envoi";
import { lignesEtapes } from "@/lib/sessions/etapes";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, resolve } from "node:path";
import { domaineWeb, sourcesCitables, urlWebSure } from "@/lib/sources/presentation";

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
import { AccueilConnecte } from "@/components/chat/accueil-connecte";
import { VueSession } from "@/components/chat/vue-session";

const A = "00000000-0000-4000-8000-00000000000a";
const MSG = "00000000-0000-4000-8000-0000000000f1";
const tick = (ms = 10) => act(() => new Promise<void>((r) => setTimeout(r, ms)));

const cours = (ordre: number, titre: string, extra: Record<string, unknown> = {}) => ({
  id: `00000000-0000-4000-8000-0000000001${String(ordre).padStart(2, "0")}`,
  ordre,
  type: "cours",
  titre,
  page_ou_section: "p. 12",
  extrait: `Extrait de ${titre}.`,
  partiel: false,
  etat: "disponible",
  image_disponible: false,
  matiere: "Réseaux",
  ...extra,
});
const web = (ordre: number, titre: string, extra: Record<string, unknown> = {}) => ({
  id: `00000000-0000-4000-8000-0000000002${String(ordre).padStart(2, "0")}`,
  ordre,
  type: "web",
  titre,
  url: `https://exemple.fr/page-${ordre}`,
  domaine: "exemple.fr",
  extrait_web: `Extrait web ${ordre}.`,
  partiel: false,
  etat: "disponible",
  image_disponible: false,
  ...extra,
});
const C1 = cours(1, "Réseaux_informatiques.pdf");
const W2 = web(2, "Guide du protocole QUIC");
const W3 = web(3, "Autre page", { domaine: "autre.org", url: "https://autre.org/x", extrait_web: "Extrait coupé…", partiel: true });

function message(contenu: string, extra: Record<string, unknown> = {}): MessageSession {
  return {
    id: MSG,
    role: "assistant",
    contenu,
    statut: "ok",
    issue: "ok",
    decision: "mixte",
    web_non_consulte: false,
    sources: [],
    cree_le: "2026-11-13T10:00:00Z",
    ...extra,
  } as unknown as MessageSession;
}
const question = {
  id: "00000000-0000-4000-8000-0000000000e1",
  role: "utilisateur",
  contenu: "Q ?",
  statut: "ok",
  cree_le: "2026-11-13T10:00:00Z",
} as MessageSession;

async function afficher(m: MessageSession) {
  listerMessages.mockResolvedValue({ items: [question, m] });
  render(<VueSession sessionId={A} />);
  return screen.findByRole("region", { name: "Conversation" });
}

function largeur(px: number) {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: (requete: string) => {
      const min = /min-width:\s*(\d+)px/.exec(requete);
      return { matches: min ? px >= Number(min[1]) : false, media: requete, addEventListener: () => {}, removeEventListener: () => {} };
    },
  });
}

beforeEach(() => {
  listerMessages.mockReset();
  creerSession.mockReset();
  envoyerQuestion.mockReset();
  push.mockReset();
  reinitialiserEnvoi();
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  window.localStorage.clear();
  largeur(1000);
});
afterEach(() => {
  cleanup();
  reinitialiserEnvoi();
  definirDelaiAdoption(5000);
  Reflect.deleteProperty(window, "matchMedia");
  document.documentElement.removeAttribute("data-panneau-extrait");
});

const PHRASE = "Vos cours ne couvrent pas cette question. Voici ce que dit le web.";
const NOTE = "Le complément web n'a pas pu être consulté ; cette réponse s'appuie sur vos cours seuls.";
const APRES = Node.DOCUMENT_POSITION_FOLLOWING;

function appeler(f: (...a: unknown[]) => unknown): string {
  try {
    return String(f(1, "t", "d"));
  } catch {
    return "";
  }
}

describe("textes", () => {
  it("les textes fixes sont ceux de la story et jamais le nom du service de recherche", () => {
    expect(TEXTES_REPONSE.ouvertureWeb).toBe(PHRASE);
    expect(TEXTES_REPONSE.webNonConsulte).toBe(NOTE);
    expect(TEXTES_ETAPES.rechercheWeb).toBe("Les cours ne suffisent pas : recherche web complémentaire");
    expect(TEXTES_SOURCES.groupeWeb).toBe("Complément web — hors des cours");
    const tout = JSON.stringify(tousLesTextes, (_c, v) => (typeof v === "function" ? appeler(v) : v));
    expect(tout).not.toMatch(/tavily/i);
  });
});

describe("étape web", () => {
  it("une étape recherche source web affiche la ligne web, sinon la recherche ordinaire", () => {
    const base = { nom: "etape", decision: null, nbDocuments: 3, nbPassages: null } as const;
    const [ligneWeb] = lignesEtapes([{ ...base, etape: "recherche", source: "web" }]);
    expect(ligneWeb.texte).toBe("Les cours ne suffisent pas : recherche web complémentaire");
    const [ordinaire] = lignesEtapes([{ ...base, etape: "recherche" }]);
    expect(ordinaire.texte).toBe("Recherche dans 3 documents");
  });
});

describe("historique rechargé", () => {
  it("décision web et issue ok : phrase fixe AVANT le texte de la Réponse", async () => {
    const zone = await afficher(message("Voici une explication.", { decision: "web", sources: [W2] }));
    const phrase = within(zone).getByTestId("ouverture-web");
    expect(phrase.textContent).toBe(PHRASE);
    const texte = within(zone).getByText("Voici une explication.");
    expect(phrase.compareDocumentPosition(texte) & APRES).toBeTruthy();
  });

  it("décision mixte : aucune phrase d'ouverture", async () => {
    const zone = await afficher(message("Texte.", { decision: "mixte", sources: [C1, W2] }));
    expect(within(zone).queryByTestId("ouverture-web")).toBeNull();
  });

  it("deux groupes distincts dans l'ordre : cours puis web, aucune chip web dans les cours", async () => {
    const zone = await afficher(message("A [1]. B [2].", { sources: [W2, C1] }));
    const deCours = within(zone).getByRole("list", { name: TEXTES_SOURCES.groupeCours });
    const deWeb = within(zone).getByRole("list", { name: TEXTES_SOURCES.groupeWeb });
    expect(deCours.compareDocumentPosition(deWeb) & APRES).toBeTruthy();
    expect(within(deCours).queryByTestId("chip-web")).toBeNull();
    expect(within(deCours).getAllByRole("button")).toHaveLength(1);
    expect(within(deWeb).getAllByTestId("chip-web")).toHaveLength(1);
  });

  it("chip web : globe et lien externe, trait pointillé, fond surface, domaine réel, lien externe annoncé", async () => {
    const zone = await afficher(message("A [2].", { sources: [W2] }));
    const chip = within(zone).getByTestId("chip-web");
    expect(chip.className).toContain("border-dashed");
    expect(chip.className).toContain("bg-surface");
    expect(chip.className).toContain("min-h-touch");
    expect(chip.className).not.toContain("accent-soft");
    expect(chip.querySelectorAll("svg[aria-hidden='true']")).toHaveLength(2);
    expect(chip.querySelector("svg.lucide-globe")).toBeTruthy();
    expect(chip.querySelector("svg.lucide-external-link")).toBeTruthy();
    expect(within(chip).getByTestId("titre-chip-web").textContent).toBe("Guide du protocole QUIC");
    expect(within(chip).getByTestId("titre-chip-web").className).toContain("truncate");
    expect(within(chip).getByTestId("domaine-chip-web").textContent).toBe("exemple.fr");
    expect(chip.querySelector(".sr-only")?.textContent).toContain("lien externe");
  });

  it("citation web : même composant, nom « Source 2 : titre, domaine », numérotation continue celle des cours", async () => {
    const zone = await afficher(message("TCP [1] et QUIC [2].", { sources: [C1, W2] }));
    const article = within(zone).getAllByRole("article")[1];
    const noms = Array.from(article.querySelectorAll("button[data-citation]")).map((b) => b.getAttribute("aria-label"));
    expect(noms).toEqual(["Source 1 : Réseaux_informatiques.pdf, page 12", "Source 2 : Guide du protocole QUIC, exemple.fr"]);
  });

  it("note de web non consulté sous la Réponse, absente sinon", async () => {
    const zone = await afficher(message("Réponse sur les cours.", { web_non_consulte: true, sources: [C1] }));
    const note = within(zone).getByTestId("note-web-non-consulte");
    expect(note.textContent).toBe(NOTE);
    expect(note.querySelector("svg.lucide-info")).toBeTruthy();
    cleanup();
    const zone2 = await afficher(message("Réponse.", { sources: [C1] }));
    expect(within(zone2).queryByTestId("note-web-non-consulte")).toBeNull();
  });

  it("AUCUNE_SOURCE_FIABLE : l'aveu seul, sans note web ni phrase d'ouverture", async () => {
    const zone = await afficher(message("", { decision: "web", issue: "AUCUNE_SOURCE_FIABLE", web_non_consulte: true }));
    expect(within(zone).getByText(MESSAGES_ERREURS.AUCUNE_SOURCE_FIABLE)).toBeTruthy();
    expect(within(zone).queryByTestId("note-web-non-consulte")).toBeNull();
    expect(within(zone).queryByTestId("ouverture-web")).toBeNull();
  });
});

describe("panneau léger d'une Source web", () => {
  it("titre, domaine, extrait échappé, Ouvrir (nouvel onglet, noopener), aucune image", async () => {
    const piege = web(2, "<img src=x onerror=alert(1)> Titre", { extrait_web: "<script>alert(1)</script> <b>gras</b>" });
    const zone = await afficher(message("QUIC [2].", { sources: [C1, piege] }));
    fireEvent.click(within(zone).getAllByRole("button", { name: /^Source 2 :/ })[0]);
    const dialogue = screen.getByRole("dialog");
    expect(within(dialogue).getByRole("heading", { level: 2 }).textContent).toBe("<img src=x onerror=alert(1)> Titre");
    expect(within(dialogue).getByTestId("domaine-web").textContent).toBe("exemple.fr");
    expect(within(dialogue).getByTestId("extrait-web").textContent).toBe("<script>alert(1)</script> <b>gras</b>");
    expect(dialogue.querySelector("script, b, img")).toBeNull();
    const ouvrir = within(dialogue).getByRole("link", { name: /Ouvrir/ });
    expect(ouvrir.getAttribute("href")).toBe("https://exemple.fr/page-2");
    expect(ouvrir.getAttribute("target")).toBe("_blank");
    expect(ouvrir.getAttribute("rel")).toBe("noopener noreferrer");
    expect(within(dialogue).queryByText("Extrait partiel")).toBeNull();
    expect(within(dialogue).queryByText(TEXTES_SOURCES.documentNonTelechargeable)).toBeNull();
  });

  it("« Extrait partiel » quand l'extrait est coupé", async () => {
    const zone = await afficher(message("A [3].", { sources: [W3] }));
    fireEvent.click(within(zone).getAllByRole("button", { name: /^Source 3 :/ })[0]);
    expect(within(screen.getByRole("dialog")).getByText("Extrait partiel")).toBeTruthy();
  });

  it.each(["javascript:alert(1)", "data:text/html,<b>x</b>", "ftp://exemple.fr/f", "//exemple.fr/x", "/relatif"])(
    "le lien %s est rendu inactif (aucun lien)",
    async (url) => {
      const zone = await afficher(message("A [2].", { sources: [web(2, "Page", { url })] }));
      fireEvent.click(within(zone).getAllByRole("button", { name: /^Source 2 :/ })[0]);
      const dialogue = screen.getByRole("dialog");
      expect(dialogue.querySelector("a")).toBeNull();
      expect(within(dialogue).getByTestId("lien-inactif")).toBeTruthy();
    },
  );

  it("Précédent et Suivant parcourent cours puis web, sans image de page pour le web", async () => {
    const zone = await afficher(message("A [1] B [2] C [3].", { sources: [W3, C1, W2] }));
    fireEvent.click(within(zone).getAllByRole("button", { name: /^Source 1 :/ })[0]);
    const dialogue = screen.getByRole("dialog");
    const titre = () => within(dialogue).getByRole("heading", { level: 2 }).textContent;
    expect(titre()).toBe("Réseaux_informatiques.pdf");
    fireEvent.click(within(dialogue).getByRole("button", { name: TEXTES_SOURCES.suivante }));
    expect(titre()).toBe("Guide du protocole QUIC");
    expect(within(dialogue).getByRole("status").textContent).toBe("Source 2 : Guide du protocole QUIC, exemple.fr");
    expect(within(dialogue).queryByRole("img")).toBeNull();
    fireEvent.click(within(dialogue).getByRole("button", { name: TEXTES_SOURCES.suivante }));
    expect(titre()).toBe("Autre page");
    expect(within(dialogue).getByRole("button", { name: TEXTES_SOURCES.suivante }).getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(within(dialogue).getByRole("button", { name: TEXTES_SOURCES.precedente }));
    expect(titre()).toBe("Guide du protocole QUIC");
    expect(document.querySelectorAll("[data-testid='panneau-extrait']")).toHaveLength(1);
  });
});

describe("fonctions de présentation", () => {
  it("cours puis web, ordre unique ; domaine de repli ; URL non http(s) refusée", () => {
    expect(sourcesCitables([W3, C1, W2, web(2, "doublon")] as never).map((s) => s.ordre)).toEqual([1, 2, 3]);
    expect(domaineWeb({ domaine: "", url: "https://www.Exemple.fr/x" })).toBe("exemple.fr");
    expect(domaineWeb({ domaine: null, url: "javascript:alert(1)" })).toBe("");
    expect(urlWebSure({ url: "javascript:alert(1)" })).toBeNull();
    expect(urlWebSure({ url: "https://exemple.fr" })).toBe("https://exemple.fr");
  });
});

describe("en direct", () => {
  const evenement = (ctrl: ReadableStreamDefaultController<Uint8Array>) => (nom: string, donnees: unknown) =>
    act(async () => {
      ctrl.enqueue(new TextEncoder().encode(`event: ${nom}\ndata: ${JSON.stringify(donnees)}\n\n`));
      await tick(0);
    });
  async function demarrer() {
    definirDelaiAdoption(60000);
    let ctrl!: ReadableStreamDefaultController<Uint8Array>;
    const flux = new ReadableStream<Uint8Array>({ start: (c) => void (ctrl = c) });
    creerSession.mockResolvedValue({ id: A, titre: null, cree_le: "2026-11-13T10:00:00Z" });
    envoyerQuestion.mockResolvedValue(flux);
    const accueil = render(<AccueilConnecte />);
    fireEvent.change(screen.getByRole("textbox", { name: "Votre question" }), { target: { value: "Qu'est-ce que QUIC ?" } });
    fireEvent.click(screen.getByRole("button", { name: "Envoyer la question" }));
    await waitFor(() => expect(push).toHaveBeenCalled());
    accueil.unmount();
    render(<VueSession sessionId={A} />);
    return evenement(ctrl);
  }
  const FIN = { message_id: MSG, statut: "ok", decision: "web", issue: "ok", web_non_consulte: false, sujet_sensible: false };
  const article = () => screen.getAllByRole("article").at(-1) as HTMLElement;

  it("étape web, phrase d'ouverture avant le texte, groupe web seul à la fin", async () => {
    const envoyer = await demarrer();
    await envoyer("etape", { etape: "analyse" });
    await envoyer("etape", { etape: "recherche", source: "web" });
    const etapes = await screen.findByTestId("etapes-recherche");
    expect(within(etapes).getByText("Les cours ne suffisent pas : recherche web complémentaire")).toBeTruthy();
    expect(etapes.querySelector("svg.lucide-globe")).toBeTruthy();
    await envoyer("etape", { etape: "generation", decision: "web" });
    await envoyer("jeton", { texte: "QUIC repose sur UDP [1]." });
    await envoyer("sources", { message_id: MSG, cours: [], web: [{ ...W2, ordre: 1 }] });
    await envoyer("fin", FIN);
    await waitFor(() => expect(within(article()).getByTestId("ouverture-web").textContent).toBe(PHRASE));
    const phrase = within(article()).getByTestId("ouverture-web");
    expect(phrase.compareDocumentPosition(within(article()).getByText(/QUIC repose sur UDP/)) & APRES).toBeTruthy();
    await waitFor(() => expect(within(article()).getByTestId("sources-web")).toBeTruthy());
    expect(within(article()).queryByTestId("sources-de-cours")).toBeNull();
    expect(screen.queryByTestId("note-web-non-consulte")).toBeNull();
  });

  it("mixte : cours puis web, citation web nommée, note si web non consulté", async () => {
    const envoyer = await demarrer();
    await envoyer("jeton", { texte: "TCP [1] et QUIC [2]." });
    await envoyer("sources", { message_id: MSG, cours: [C1], web: [W2] });
    await envoyer("fin", { ...FIN, decision: "mixte", web_non_consulte: true });
    await waitFor(() => expect(within(article()).getByTestId("sources-web")).toBeTruthy());
    const zoneCours = within(article()).getByTestId("sources-de-cours");
    const zoneWeb = within(article()).getByTestId("sources-web");
    expect(zoneCours.compareDocumentPosition(zoneWeb) & APRES).toBeTruthy();
    expect(within(article()).getByRole("button", { name: "Source 2 : Guide du protocole QUIC, exemple.fr" })).toBeTruthy();
    expect(within(article()).queryByTestId("ouverture-web")).toBeNull();
    expect(within(article()).getByTestId("note-web-non-consulte").textContent).toBe(NOTE);
  });

  it("AUCUNE_SOURCE_FIABLE avec web non consulté : aveu seul, sans note web", async () => {
    const envoyer = await demarrer();
    await envoyer("etape", { etape: "recherche", source: "web" });
    await envoyer("fin", { ...FIN, issue: "AUCUNE_SOURCE_FIABLE", web_non_consulte: true });
    await waitFor(() => expect(screen.getAllByText(MESSAGES_ERREURS.AUCUNE_SOURCE_FIABLE).length).toBeGreaterThan(0));
    expect(screen.queryByTestId("note-web-non-consulte")).toBeNull();
    expect(screen.queryByTestId("ouverture-web")).toBeNull();
  });

  it("coupure en direct avec décision web : aucune phrase d'ouverture ni note (parité avec l'historique)", async () => {
    const envoyer = await demarrer();
    await envoyer("etape", { etape: "generation", decision: "web" });
    await envoyer("jeton", { texte: "Début de réponse" });
    await envoyer("erreur", { type: "panne", code: "FOURNISSEUR_IA_INDISPONIBLE" });
    await waitFor(() => expect(screen.getAllByText(/Début de réponse/).length).toBeGreaterThan(0));
    expect(screen.queryByTestId("ouverture-web")).toBeNull();
    expect(screen.queryByTestId("note-web-non-consulte")).toBeNull();
  });

  it("l'étape seule ne suffit pas : la phrase n'apparaît qu'à la réception de `fin` ok", async () => {
    const envoyer = await demarrer();
    await envoyer("etape", { etape: "generation", decision: "web" });
    await envoyer("jeton", { texte: "Texte en cours" });
    await waitFor(() => expect(screen.getAllByText(/Texte en cours/).length).toBeGreaterThan(0));
    expect(screen.queryByTestId("ouverture-web")).toBeNull();
    await envoyer("fin", FIN);
    await waitFor(() => expect(screen.getByTestId("ouverture-web")).toBeTruthy());
  });
});

describe("relecture 3.11b", () => {
  it("historique erreur ou interrompue : ni phrase d'ouverture ni note web", async () => {
    for (const statut of ["erreur", "interrompue"]) {
      const zone = await afficher(message("Texte partiel.", { statut, decision: "web", web_non_consulte: true, sources: [W2] }));
      expect(within(zone).queryByTestId("ouverture-web")).toBeNull();
      expect(within(zone).queryByTestId("note-web-non-consulte")).toBeNull();
      cleanup();
    }
  });

  it.each([
    ["userinfo", "https://user:mdp@exemple.fr/p"],
    ["userinfo sans mot de passe", "https://user@exemple.fr/p"],
    ["espace", "https://exemple.fr/a b"],
    ["caractère de contrôle", "https://exemple.fr/a\u0001b"],
    ["vbscript", "vbscript:msgbox(1)"],
    ["domaine incohérent", "https://autre-site.fr/p"],
  ])("lien inactif : %s", (_nom, url) => {
    expect(urlWebSure({ url, domaine: "exemple.fr" })).toBeNull();
  });

  it("HTTP:// en majuscules et domaine avec www ou majuscules : lien actif", () => {
    expect(urlWebSure({ url: "HTTP://Exemple.FR/p", domaine: "exemple.fr" })).toBe("HTTP://Exemple.FR/p");
    expect(urlWebSure({ url: "https://www.exemple.fr/p", domaine: "exemple.fr" })).toBe("https://www.exemple.fr/p");
  });

  it("domaine incohérent : l'hôte réel est affiché sans lien ; le lien valide porte no-referrer", async () => {
    const zone = await afficher(message("A [2].", { sources: [web(2, "Page", { url: "https://reel.example/p", domaine: "faux.fr" })] }));
    expect(domaineWeb({ url: "https://reel.example/p", domaine: "faux.fr" })).toBe("reel.example");
    fireEvent.click(within(zone).getAllByRole("button", { name: /^Source 2 :/ })[0]);
    expect(within(screen.getByRole("dialog")).getByTestId("domaine-web").textContent).toBe("reel.example");
    expect(screen.getByRole("dialog").querySelector("a")).toBeNull();
    cleanup();
    const zone2 = await afficher(message("A [2].", { sources: [W2] }));
    fireEvent.click(within(zone2).getAllByRole("button", { name: /^Source 2 :/ })[0]);
    expect(within(screen.getByRole("dialog")).getByRole("link", { name: /Ouvrir/ }).getAttribute("referrerpolicy")).toBe("no-referrer");
  });

  it("domaine vide : repli documenté sur l'hôte de l'URL", () => {
    expect(domaineWeb({ domaine: "", url: "https://www.exemple.fr/x" })).toBe("exemple.fr");
    expect(urlWebSure({ url: "https://exemple.fr/x", domaine: "" })).toBe("https://exemple.fr/x");
  });

  it("chip web : titre et domaine très longs se tronquent, la chip ne déborde pas (classes)", async () => {
    const hote = "d".repeat(60) + ".fr";
    const zone = await afficher(message("A [2].", { sources: [web(2, "T".repeat(300), { domaine: hote, url: `https://${hote}/p` })] }));
    const chip = within(zone).getByTestId("chip-web");
    expect(chip.className).toContain("overflow-hidden");
    expect(chip.className).toContain("max-w-full");
    for (const el of [within(chip).getByTestId("titre-chip-web"), within(chip).getByTestId("domaine-chip-web")]) {
      expect(el.className).toContain("truncate");
      expect(el.className).toContain("min-w-0");
      expect(el.className).not.toContain("shrink-0");
    }
  });

  it("sourcesCitables : un ordre dupliqué garde la Source de cours (identité) et écarte la web", () => {
    const retenues = sourcesCitables([web(1, "Web de même ordre"), C1] as never);
    expect(retenues).toHaveLength(1);
    expect(retenues[0]).toBe(C1);
  });

  it("5 cours puis 5 web : marqueurs [10] et [12] gérés, numérotation continue", async () => {
    const cs = [1, 2, 3, 4, 5].map((n) => cours(n, `Cours${n}.pdf`));
    const ws = [6, 7, 8, 9, 10].map((n) => web(n, `Web ${n}`));
    const zone = await afficher(message("A [10]. B [12]. C [5].", { sources: [...ws, ...cs] }));
    const article = within(zone).getAllByRole("article")[1];
    const noms = Array.from(article.querySelectorAll("button[data-citation]")).map((b) => b.getAttribute("aria-label"));
    expect(noms).toEqual(["Source 10 : Web 10, exemple.fr", "Source 5 : Cours5.pdf, page 12"]);
    expect(article.textContent).not.toContain("[12]");
    expect(within(zone).getAllByTestId("chip-web")).toHaveLength(5);
  });

  it("le focus reste sur Précédent/Suivant après navigation cours puis web", async () => {
    const zone = await afficher(message("A [1].", { sources: [C1, W2, W3] }));
    fireEvent.click(within(zone).getAllByRole("button", { name: /^Source 1 :/ })[0]);
    const dialogue = screen.getByRole("dialog");
    const suivant = within(dialogue).getByRole("button", { name: TEXTES_SOURCES.suivante });
    suivant.focus();
    fireEvent.click(suivant);
    expect(document.activeElement).toBe(within(dialogue).getByRole("button", { name: TEXTES_SOURCES.suivante }));
    const precedent = within(dialogue).getByRole("button", { name: TEXTES_SOURCES.precedente });
    precedent.focus();
    fireEvent.click(precedent);
    expect(document.activeElement).toBe(within(dialogue).getByRole("button", { name: TEXTES_SOURCES.precedente }));
  });

  it("groupe web avec « +N sources » quand les chips dépassent deux lignes", async () => {
    const ws = Array.from({ length: 8 }, (_, i) => web(i + 1, `Page web numéro ${i + 1}`));
    const off = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "offsetWidth");
    const cli = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "clientWidth");
    Object.defineProperty(HTMLElement.prototype, "offsetWidth", { configurable: true, get: () => 200 });
    Object.defineProperty(HTMLElement.prototype, "clientWidth", { configurable: true, get: () => 420 });
    try {
      const zone = await afficher(message("Texte.", { sources: ws }));
      const groupe = within(zone).getByRole("list", { name: TEXTES_SOURCES.groupeWeb });
      await waitFor(() => expect(within(groupe).getByRole("button", { name: /^\+\d+ sources?$/ })).toBeTruthy());
      expect(within(groupe).getAllByTestId("chip-web").length).toBeLessThan(8);
    } finally {
      if (off) Object.defineProperty(HTMLElement.prototype, "offsetWidth", off);
      else Reflect.deleteProperty(HTMLElement.prototype, "offsetWidth");
      if (cli) Object.defineProperty(HTMLElement.prototype, "clientWidth", cli);
      else Reflect.deleteProperty(HTMLElement.prototype, "clientWidth");
    }
  });

  it("jamais « Tavily » : toutes les valeurs de lib/messages (fonctions, plusieurs jeux d'arguments) et le code des composants", () => {
    const jeux: unknown[][] = [[], [0], [1], [2, "Titre"], [3, "Titre", "exemple.fr"], [1, "t", 2], ["Titre", 1], [null], ["x"], [12, "t", null]];
    const textes: string[] = [];
    const parcourir = (v: unknown, profondeur = 0) => {
      if (typeof v === "string") textes.push(v);
      else if (typeof v === "function") {
        for (const args of jeux) {
          try {
            parcourir((v as (...a: unknown[]) => unknown)(...args), profondeur + 1);
          } catch {
            /* arguments non adaptés à cette fonction */
          }
        }
      } else if (v && typeof v === "object" && profondeur < 6) Object.values(v).forEach((x) => parcourir(x, profondeur + 1));
    };
    parcourir(tousLesTextes);
    expect(textes.length).toBeGreaterThan(100);
    expect(textes.filter((t) => /tavily/i.test(t))).toEqual([]);
    const racine = resolve(process.cwd(), "src");
    const fichiers = (dir: string): string[] =>
      readdirSync(dir).flatMap((n) => {
        const c = join(dir, n);
        return statSync(c).isDirectory() ? fichiers(c) : /\.tsx?$/.test(n) && !n.includes(".test.") ? [c] : [];
      });
    const fautifs = [
      ...fichiers(join(racine, "components", "sources")),
      ...fichiers(join(racine, "components", "chat")),
    ].filter((f) => /tavily/i.test(readFileSync(f, "utf-8")));
    expect(fautifs).toEqual([]);
  });

  it("contrat : `etape.source` est déclaré dans le schéma SSE du backend", () => {
    const schema = JSON.parse(readFileSync(resolve(process.cwd(), "../backend/contrats/evenements-sse.schema.json"), "utf-8")) as {
      $defs: Record<string, { properties?: Record<string, unknown> }>;
    };
    const etape = Object.values(schema.$defs).find((d) => d.properties && "nb_passages" in d.properties && "source" in d.properties);
    expect(etape).toBeTruthy();
    expect(JSON.stringify(etape?.properties?.source)).toContain('"web"');
  });
});
