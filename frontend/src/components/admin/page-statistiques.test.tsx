import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { ErreurApi } from "@/lib/api/client";

const lireStatistiques = vi.fn();
const lireGardeFous = vi.fn(); // story 6.7 : bloc « Déclenchements de garde-fous » (testé dans bloc-garde-fous.test.tsx)
vi.mock("@/lib/admin/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/admin/api")>()),
  lireStatistiques: (...a: unknown[]) => lireStatistiques(...a),
  lireGardeFous: (...a: unknown[]) => lireGardeFous(...a),
}));

import { PageStatistiques } from "./page-statistiques";

const ID = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const serie = (n: number, valeur = (i: number) => i) =>
  Array.from({ length: n }, (_, i) => ({ jour: `2026-03-${String(30 - n + 1 + i).padStart(2, "0")}`, n: valeur(i) }));

function stats(extra: Record<string, unknown> = {}) {
  return {
    donnees_suffisantes: true,
    matieres: [
      { matiere_id: ID(1), nom: "Cryptographie", questions: 149 },
      { matiere_id: ID(2), nom: "Réseaux", questions: 120 },
    ],
    documents: [
      { document_id: ID(11), nom: "Cours de cryptographie asymétrique et symétrique, chapitre 4 (version finale).pdf", matiere: "Cryptographie", citations: 31 },
      { document_id: ID(12), nom: "<img src=x onerror=alert(1)>", matiere: "Réseaux", citations: 7 },
    ],
    documents_jamais_cites: [{ document_id: ID(13), nom: "TD 3 de systèmes", matiere: "Systèmes" }],
    serie_questions: serie(30, (i) => i + 1),
    serie_erreurs: serie(30, (i) => (i === 29 ? 3 : 0)),
    totaux: { questions: 465, erreurs: 3 },
    ...extra,
  };
}

beforeEach(() => {
  lireStatistiques.mockReset();
  lireGardeFous.mockReset();
  lireGardeFous.mockReturnValue(new Promise(() => {})); // jamais résolu : ces tests ne portent que sur les quatre premiers blocs
});
afterEach(cleanup);

async function ouvrir(d: unknown = stats()) {
  lireStatistiques.mockResolvedValue(d);
  render(<PageStatistiques />);
  await screen.findByRole("heading", { level: 2, name: "Matières les plus interrogées" });
}

const bloc = (titre: string) => screen.getByRole("region", { name: titre });

describe("page Statistiques : structure", () => {
  it("titre, texte d'en-tête de confidentialité, quatre blocs dans l'ordre, chacun avec titre, période, explication et bouton", async () => {
    await ouvrir();
    expect(screen.getByRole("heading", { level: 1, name: "Statistiques" })).toBeTruthy();
    expect(screen.getByText("Données agrégées et anonymes : aucune question individuelle n'est lisible.")).toBeTruthy();
    expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual([
      "Matières les plus interrogées",
      "Documents les plus cités",
      "Évolution des questions",
      "Erreurs de l'assistant",
    ]);
    for (const titre of ["Matières les plus interrogées", "Documents les plus cités", "Évolution des questions", "Erreurs de l'assistant"]) {
      const b = bloc(titre);
      expect(within(b).getByText(/30 derniers jours, jours UTC/)).toBeTruthy();
      expect(within(b).getByRole("button", { name: "Afficher en tableau" })).toBeTruthy();
    }
    expect(screen.getByText("Pannes du service de réponse ou de recherche, hors refus et retraits")).toBeTruthy();
    expect(lireStatistiques).toHaveBeenCalledWith(30, expect.anything());
  });

  it("totaux sur la période pour les deux courbes", async () => {
    await ouvrir();
    expect(within(bloc("Évolution des questions")).getByText("465 questions sur la période")).toBeTruthy();
    expect(within(bloc("Erreurs de l'assistant")).getByText("3 erreurs sur la période")).toBeTruthy();
  });
});

describe("page Statistiques : classements", () => {
  it("barres : nom à gauche, valeur à droite, un seul ton d'accent, image nommée par un résumé chiffré", async () => {
    await ouvrir();
    const image = within(bloc("Matières les plus interrogées")).getByRole("img", {
      name: "Matières les plus interrogées sur 30 jours : Cryptographie 149, Réseaux 120.",
    });
    expect(image.querySelectorAll("rect")).toHaveLength(2);
    for (const r of Array.from(image.querySelectorAll("rect"))) expect(r.getAttribute("class")).toContain("fill-accent-vis");
    expect(within(image as unknown as HTMLElement).getByText("149")).toBeTruthy();
    expect(image.querySelector("[style]")).toBeNull();
  });

  it("nom de Document long tronqué au milieu, nom complet en alternative accessible (infobulle, résumé, tableau)", async () => {
    await ouvrir();
    const complet = "Cours de cryptographie asymétrique et symétrique, chapitre 4 (version finale).pdf";
    const image = within(bloc("Documents les plus cités")).getByRole("img", { name: new RegExp("Documents les plus cités sur 30 jours") });
    expect(image.getAttribute("aria-label")).toContain(complet);
    const titres = Array.from(image.querySelectorAll("title")).map((t) => t.textContent);
    expect(titres).toContain(complet);
    const textes = Array.from(image.querySelectorAll("text")).map((t) =>
      Array.from(t.childNodes).filter((n) => n.nodeType === 3).map((n) => n.textContent).join(""),
    );
    expect(textes.some((t) => t.includes("…") && !t.includes("version finale"))).toBe(true);
    fireEvent.click(within(bloc("Documents les plus cités")).getByRole("button", { name: "Afficher en tableau" }));
    expect(within(bloc("Documents les plus cités")).getByText(complet)).toBeTruthy();
  });

  it("un nom de Document contenant du HTML est échappé à l'affichage (graphique et tableau)", async () => {
    await ouvrir();
    expect(document.querySelector("img")).toBeNull();
    fireEvent.click(within(bloc("Documents les plus cités")).getByRole("button", { name: "Afficher en tableau" }));
    expect(within(bloc("Documents les plus cités")).getByText("<img src=x onerror=alert(1)>")).toBeTruthy();
    expect(document.querySelector("img")).toBeNull();
  });

  it("« Afficher en tableau » : tableau (Matière, Questions) puis retour ; annonce", async () => {
    await ouvrir();
    const b = bloc("Matières les plus interrogées");
    fireEvent.click(within(b).getByRole("button", { name: "Afficher en tableau" }));
    const tableau = within(b).getByRole("table", { name: "Matières les plus interrogées, en tableau" });
    expect(within(tableau).getByRole("columnheader", { name: "Matière" })).toBeTruthy();
    expect(within(tableau).getByRole("columnheader", { name: "Questions" })).toBeTruthy();
    expect(within(tableau).getAllByTestId("ligne-alternative")).toHaveLength(2);
    expect(within(b).queryByRole("img")).toBeNull();
    expect((document.querySelector('[aria-live="polite"]') as HTMLElement).textContent).toBe("Tableau affiché");
    expect(tableau.getAttribute("tabindex")).toBe("0");
    fireEvent.click(within(b).getByRole("button", { name: "Afficher le graphique" }));
    expect(within(b).getByRole("img")).toBeTruthy();
  });

  it("« Jamais cité sur la période : » liste le Document et sa Matière, puis le conseil ; absente quand la liste est vide", async () => {
    await ouvrir();
    const b = bloc("Documents les plus cités");
    expect(within(b).getByText("Jamais cité sur la période :")).toBeTruthy();
    expect(within(b).getByText("TD 3 de systèmes", { exact: false })).toBeTruthy();
    expect(within(b).getByText("(Systèmes)")).toBeTruthy();
    expect(within(b).getByText("Pensez à vérifier qu'il est bien indexé.")).toBeTruthy();
    cleanup();
    await ouvrir(stats({ documents_jamais_cites: [] }));
    expect(screen.queryByText("Jamais cité sur la période :")).toBeNull();
    expect(screen.queryByText("Pensez à vérifier qu'il est bien indexé.")).toBeNull();
  });
});

describe("page Statistiques : courbes", () => {
  it("image nommée par un résumé chiffré, un marqueur par point, alternative en tableau (Jour, valeur)", async () => {
    await ouvrir();
    const b = bloc("Évolution des questions");
    const image = within(b).getByRole("img", { name: "Évolution des questions sur 30 jours : total 465, maximum 30 le 30/03." });
    expect(image.querySelectorAll("circle")).toHaveLength(30);
    fireEvent.click(within(b).getByRole("button", { name: "Afficher en tableau" }));
    const tableau = within(b).getByRole("table");
    expect(within(tableau).getByRole("columnheader", { name: "Jour" })).toBeTruthy();
    expect(within(tableau).getByRole("columnheader", { name: "Questions" })).toBeTruthy();
    expect(within(tableau).getAllByTestId("ligne-alternative")).toHaveLength(30);
    cleanup();
    await ouvrir();
    const erreurs = bloc("Erreurs de l'assistant");
    expect(within(erreurs).getByRole("img", { name: "Erreurs de l'assistant sur 30 jours : total 3, maximum 3 le 30/03." })).toBeTruthy();
    fireEvent.click(within(erreurs).getByRole("button", { name: "Afficher en tableau" }));
    expect(within(within(erreurs).getByRole("table")).getByRole("columnheader", { name: "Erreurs" })).toBeTruthy();
  });
});

describe("page Statistiques : états", () => {
  it("données insuffisantes : « Pas assez de données… » dans chaque bloc, sans courbe ni barre ni bouton", async () => {
    await ouvrir(
      stats({ donnees_suffisantes: false, matieres: [], documents: [], documents_jamais_cites: [], serie_questions: [], serie_erreurs: [], totaux: { questions: 0, erreurs: 0 } }),
    );
    expect(screen.getAllByText("Pas assez de données pour afficher ce graphique.")).toHaveLength(4);
    expect(screen.queryByRole("img")).toBeNull();
    expect(screen.queryByRole("button", { name: /Afficher/ })).toBeNull();
    expect(screen.queryByText(/sur la période/)).toBeNull();
  });

  it("classement vide avec données suffisantes : « Aucune donnée sur cette période. » (courbes toujours affichées)", async () => {
    await ouvrir(stats({ matieres: [], documents: [], documents_jamais_cites: [] }));
    expect(screen.getAllByText("Aucune donnée sur cette période.")).toHaveLength(2);
    expect(within(bloc("Matières les plus interrogées")).queryByRole("img")).toBeNull();
    expect(within(bloc("Évolution des questions")).getByRole("img")).toBeTruthy();
  });

  it("chargement : squelettes puis contenu", async () => {
    let fin: (v: unknown) => void = () => {};
    lireStatistiques.mockReturnValue(new Promise((r) => (fin = r)));
    render(<PageStatistiques />);
    expect(screen.getByRole("status", { name: "Chargement des statistiques" })).toBeTruthy();
    expect(screen.queryByRole("region")).toBeNull();
    await act(async () => fin(stats()));
    expect(screen.queryByRole("status", { name: "Chargement des statistiques" })).toBeNull();
    expect(screen.getAllByRole("region")).toHaveLength(4);
  });

  it("erreur : « Les statistiques n'ont pas pu être chargées. » et « Réessayer » ; Réessayer recharge", async () => {
    lireStatistiques.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    render(<PageStatistiques />);
    expect((await screen.findByRole("alert")).textContent).toBe("Les statistiques n'ont pas pu être chargées.");
    expect(screen.queryByRole("region")).toBeNull();
    lireStatistiques.mockResolvedValue(stats());
    fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
    await screen.findByRole("heading", { level: 2, name: "Matières les plus interrogées" });
    expect(lireStatistiques).toHaveBeenCalledTimes(2);
  });
});

describe("page Statistiques : période", () => {
  it("groupe 7 jours / 30 jours (30 par défaut, état actif porté par la coche et le contour, pas la couleur seule)", async () => {
    await ouvrir();
    const groupe = screen.getByRole("radiogroup", { name: "Période" });
    expect((within(groupe).getByRole("radio", { name: "30 jours" }) as HTMLInputElement).checked).toBe(true);
    const actif = within(groupe).getByText("30 jours").closest("label") as HTMLElement;
    expect(actif.querySelector("svg")).not.toBeNull();
    expect((within(groupe).getByText("7 jours").closest("label") as HTMLElement).querySelector("svg")).toBeNull();
  });

  it("changement de période : nouvel appel, blocs conservés sous aria-busy jusqu'à la réponse, annonce, titres à jour", async () => {
    await ouvrir();
    let fin: (v: unknown) => void = () => {};
    lireStatistiques.mockReturnValue(new Promise((r) => (fin = r)));
    fireEvent.click(screen.getByRole("radio", { name: "7 jours" }));
    expect(lireStatistiques).toHaveBeenLastCalledWith(7, expect.anything());
    expect(screen.getAllByRole("region")).toHaveLength(4); // blocs conservés
    expect(document.querySelector('[aria-busy="true"]')).not.toBeNull();
    expect(screen.queryByRole("status", { name: "Chargement des statistiques" })).toBeNull();
    expect(within(bloc("Matières les plus interrogées")).getByText(/30 derniers jours/)).toBeTruthy(); // données encore celles de 30 jours
    expect((document.querySelector('[aria-live="polite"]') as HTMLElement).textContent).toBe("Période : 7 jours");
    await act(async () => fin(stats({ serie_questions: serie(7), serie_erreurs: serie(7, () => 0) })));
    expect(document.querySelector('[aria-busy="true"]')).toBeNull();
    expect(within(bloc("Matières les plus interrogées")).getByText(/7 derniers jours, jours UTC/)).toBeTruthy();
    expect(within(bloc("Évolution des questions")).getByRole("img").getAttribute("aria-label")).toContain("sur 7 jours");
  });

  it("réponse d'une période périmée ignorée", async () => {
    await ouvrir();
    let fin30: (v: unknown) => void = () => {};
    lireStatistiques.mockReturnValueOnce(new Promise((r) => (fin30 = r)));
    fireEvent.click(screen.getByRole("radio", { name: "7 jours" }));
    lireStatistiques.mockResolvedValueOnce(stats({ totaux: { questions: 7, erreurs: 0 } }));
    fireEvent.click(screen.getByRole("radio", { name: "30 jours" }));
    await act(async () => fin30(stats({ totaux: { questions: 999, erreurs: 0 } })));
    expect(screen.queryByText("999 questions sur la période")).toBeNull();
  });
});

describe("page Statistiques : confidentialité", () => {
  it("les types générés n'ont aucun champ de question, de Session ni d'identité d'Étudiant", () => {
    const schema = readFileSync(resolve(process.cwd(), "src/lib/api/schema.ts"), "utf8");
    for (const nom of ["Statistiques", "MatiereInterrogee", "DocumentCite", "DocumentJamaisCite", "TotauxStatistiques", "TableauDeBord", "PointJour", "DocumentRecent"]) {
      const m = new RegExp(`\\n {8}${nom}: \\{([\\s\\S]*?)\\n {8}\\};`).exec(schema);
      expect(m, nom).not.toBeNull();
      const champs = Array.from((m as RegExpExecArray)[1].matchAll(/^ {12}([a-z_]+)\??:/gm)).map((c) => c[1]);
      expect(champs.length, nom).toBeGreaterThan(0);
      for (const interdit of ["email", "contenu", "titre", "resume", "evaluation", "session_id", "message_id", "profil_id", "question", "texte", "ip", "nom_etudiant"]) {
        expect(champs, nom).not.toContain(interdit);
      }
    }
  });

  it("la page n'affiche ni adresse ni identifiant d'Étudiant", async () => {
    await ouvrir();
    expect(document.body.textContent).not.toMatch(/@/);
  });
});
