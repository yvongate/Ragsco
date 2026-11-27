import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi } from "@/lib/api/client";

const lireTableauDeBord = vi.fn();
vi.mock("@/lib/admin/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/admin/api")>()),
  lireTableauDeBord: (...a: unknown[]) => lireTableauDeBord(...a),
}));

import { PageTableauDeBord } from "./page-tableau-de-bord";

const ID = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;

/** 30 jours consécutifs jusqu'au 2026-03-30 ; n = jour du mois (maximum 30 le dernier jour). */
const serie30 = Array.from({ length: 30 }, (_, i) => ({ jour: `2026-03-${String(i + 1).padStart(2, "0")}`, n: i + 1 }));

function donnees(extra: Record<string, unknown> = {}) {
  return {
    documents: { total: 38, indexes: 35, en_cours: 2, en_attente: 0, en_echec: 1 },
    etudiants: { inscrits: 12, desactives: 0 },
    sessions_creees: 96,
    questions: { total: 465, sept_jours: 189, trente_jours: 465 },
    serie_questions: serie30,
    documents_recents: [
      { id: ID(1), nom: "Cours de cryptographie.pdf", statut: "termine", date: "2020-03-04T10:00:00Z" },
      { id: ID(2), nom: "<img src=x onerror=alert(1)>", statut: "echec", date: "2020-03-03T10:00:00Z" },
    ],
    ...extra,
  };
}

beforeEach(() => lireTableauDeBord.mockReset());
afterEach(cleanup);

async function ouvrir(d: unknown = donnees()) {
  lireTableauDeBord.mockResolvedValue(d);
  render(<PageTableauDeBord />);
  await screen.findByRole("group", { name: /^Documents : / });
}

describe("tableau de bord : tuiles", () => {
  it("titre, un groupe nommé par tuile avec le résumé complet, chiffres affichés", async () => {
    await ouvrir();
    expect(screen.getByRole("heading", { level: 1, name: "Tableau de bord" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Documents : 38 au total, 35 indexés, 2 en cours, 1 en échec" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Étudiants : 12 inscrits" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Sessions créées : 96" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Questions : 465 au total, 189 sur 7 jours, 465 sur 30 jours" })).toBeTruthy();
    const valeurs = screen.getAllByTestId("valeur-tuile").map((n) => n.textContent?.replace(/\s/g, " "));
    expect(valeurs).toEqual(["38", "12", "96", "465"]);
    expect(screen.getByText("35 indexés")).toBeTruthy();
    expect(screen.getByText("2 en cours")).toBeTruthy();
    expect(screen.getByText("189 sur 7 jours")).toBeTruthy();
    expect(screen.getByText("465 sur 30 jours")).toBeTruthy();
  });

  it("« en attente » seulement si non nul ; « dont désactivés » seulement si non nul", async () => {
    await ouvrir();
    expect(screen.queryByText(/en attente/)).toBeNull();
    expect(screen.queryByText(/désactivé/)).toBeNull();
    cleanup();
    await ouvrir(donnees({ documents: { total: 4, indexes: 1, en_cours: 1, en_attente: 2, en_echec: 0 }, etudiants: { inscrits: 3, desactives: 1 } }));
    expect(screen.getByText("2 en attente")).toBeTruthy();
    expect(screen.getByText("dont 1 désactivé")).toBeTruthy();
    expect(screen.getByRole("group", { name: "Documents : 4 au total, 1 indexé, 1 en cours, 0 en échec, 2 en attente" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Étudiants : 3 inscrits, dont 1 désactivé" })).toBeTruthy();
  });

  it("un Document en échec porte l'icône x-circle ET le libellé (jamais la couleur seule)", async () => {
    await ouvrir();
    const ligne = screen.getByText("1 en échec").closest("li") as HTMLElement;
    expect(ligne.querySelector("svg")).not.toBeNull();
    expect(ligne.className).toContain("text-danger");
    cleanup();
    await ouvrir(donnees({ documents: { total: 3, indexes: 3, en_cours: 0, en_attente: 0, en_echec: 0 } }));
    const zero = screen.getByText("0 en échec").closest("li") as HTMLElement;
    expect(zero.querySelector("svg")).toBeNull();
    expect(zero.className).not.toContain("text-danger");
  });

  it("« Voir les Documents » mène à /admin/documents", async () => {
    await ouvrir();
    expect(screen.getByRole("link", { name: "Voir les Documents" }).getAttribute("href")).toBe("/admin/documents");
  });
});

describe("tableau de bord : états", () => {
  it("chargement : squelettes neutres (pas de tuile à zéro), puis le contenu ; un seul appel, aucun sondage", async () => {
    vi.useFakeTimers();
    try {
      let fin: (v: unknown) => void = () => {};
      lireTableauDeBord.mockReturnValue(new Promise((r) => (fin = r)));
      render(<PageTableauDeBord />);
      expect(screen.getByRole("status", { name: "Chargement du tableau de bord" })).toBeTruthy();
      expect(screen.queryByRole("group")).toBeNull();
      await act(async () => fin(donnees()));
      expect(screen.queryByRole("status", { name: "Chargement du tableau de bord" })).toBeNull();
      expect(screen.getAllByRole("group")).toHaveLength(4);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(10 * 60_000);
      });
      expect(lireTableauDeBord).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("erreur : message et « Réessayer », jamais de tuiles à zéro ; Réessayer recharge", async () => {
    lireTableauDeBord.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    render(<PageTableauDeBord />);
    expect((await screen.findByRole("alert")).textContent).toBe("Le tableau de bord n'a pas pu être chargé.");
    expect(screen.queryByRole("group")).toBeNull();
    lireTableauDeBord.mockResolvedValue(donnees());
    fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
    await screen.findByRole("group", { name: /^Documents : / });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(lireTableauDeBord).toHaveBeenCalledTimes(2);
  });

  it("aucune activité : « Aucune activité pour le moment. » remplace Étudiants, Sessions, Questions et le graphique ; Documents reste", async () => {
    await ouvrir(donnees({ etudiants: { inscrits: 0, desactives: 0 }, sessions_creees: 0, questions: { total: 0, sept_jours: 0, trente_jours: 0 }, serie_questions: [] }));
    expect(screen.getByText("Aucune activité pour le moment.")).toBeTruthy();
    expect(screen.getAllByRole("group")).toHaveLength(1);
    expect(screen.getByRole("group", { name: /^Documents : 38 au total/ })).toBeTruthy();
    expect(screen.queryByRole("group", { name: /^Étudiants/ })).toBeNull();
    expect(screen.queryByRole("img")).toBeNull();
    expect(screen.queryByRole("radiogroup")).toBeNull();
    expect(screen.queryByText("Questions par jour")).toBeNull();
  });

  it("aucun document : message d'invitation et lien « Importer des documents » ; la tuile Documents garde ses chiffres exacts", async () => {
    await ouvrir(donnees({ documents: { total: 0, indexes: 0, en_cours: 0, en_attente: 0, en_echec: 0 }, documents_recents: [] }));
    expect(screen.getByText("Aucun document pour le moment. Importez le premier pour que les Étudiants puissent l'interroger.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Importer des documents" }).getAttribute("href")).toBe("/admin/documents");
    expect(screen.getByRole("group", { name: "Documents : 0 au total, 0 indexé, 0 en cours, 0 en échec" })).toBeTruthy();
  });
});

describe("tableau de bord : graphique « Questions par jour »", () => {
  it("image nommée par un résumé chiffré, note de confidentialité, mention « jours UTC », 30 jours par défaut", async () => {
    await ouvrir();
    expect(screen.getByRole("img", { name: "Questions par jour sur 30 jours : total 465, maximum 30 le 30/03." })).toBeTruthy();
    expect(screen.getByText("Nombre de questions posées par l'ensemble des étudiants. Aucun contenu de session n'est affiché.")).toBeTruthy();
    expect(screen.getByText(/jours UTC/)).toBeTruthy();
    expect(screen.getByRole("heading", { level: 2, name: "Questions par jour" })).toBeTruthy();
    expect((screen.getByRole("radio", { name: "30 jours" }) as HTMLInputElement).checked).toBe(true);
  });

  it("le graphique est dessiné en SVG sans style en ligne : un marqueur par point, un seul ton d'accent, étiquettes du dernier et du plus haut point", async () => {
    await ouvrir();
    const svg = screen.getByRole("img", { name: /Questions par jour/ });
    expect(svg.querySelectorAll("circle")).toHaveLength(30);
    expect(svg.querySelectorAll("polyline")).toHaveLength(1);
    expect(svg.querySelector("polyline")?.getAttribute("class")).toContain("stroke-accent-vis");
    expect(svg.querySelector("[style]")).toBeNull();
    // Dernier point = plus haut : une seule étiquette directe « 30 ».
    expect(within(svg as unknown as HTMLElement).getAllByText("30")).toHaveLength(2); // étiquette du point et maximum de l'axe
  });

  it("7 jours : série redessinée sans nouvel appel ; retour à 30 jours", async () => {
    await ouvrir();
    fireEvent.click(screen.getByRole("radio", { name: "7 jours" }));
    const sept = screen.getByRole("img", { name: /Questions par jour sur 7 jours/ });
    expect(sept.getAttribute("aria-label")).toBe("Questions par jour sur 7 jours : total 189, maximum 30 le 30/03.");
    expect(sept.querySelectorAll("circle")).toHaveLength(7);
    expect((screen.getByRole("radio", { name: "7 jours" }) as HTMLInputElement).checked).toBe(true);
    fireEvent.click(screen.getByRole("radio", { name: "30 jours" }));
    expect(screen.getByRole("img", { name: /sur 30 jours/ }).querySelectorAll("circle")).toHaveLength(30);
    expect(lireTableauDeBord).toHaveBeenCalledTimes(1);
  });

  it("changement de période annoncé une fois (aria-live polite)", async () => {
    await ouvrir();
    fireEvent.click(screen.getByRole("radio", { name: "7 jours" }));
    const zone = document.querySelector('[aria-live="polite"]') as HTMLElement;
    expect(zone.textContent).toBe("Période : 7 jours");
  });

  it("« Afficher en tableau » remplace le graphique par un tableau (Jour, Questions) ; retour au graphique ; annonces", async () => {
    await ouvrir();
    const bouton = screen.getByRole("button", { name: "Afficher en tableau" });
    fireEvent.click(bouton);
    expect(screen.queryByRole("img", { name: /Questions par jour/ })).toBeNull();
    const tableau = screen.getByRole("table", { name: "Questions par jour, en tableau" });
    expect(within(tableau).getByRole("columnheader", { name: "Jour" })).toBeTruthy();
    expect(within(tableau).getByRole("columnheader", { name: "Questions" })).toBeTruthy();
    expect(within(tableau).getAllByTestId("ligne-alternative")).toHaveLength(30);
    expect(within(tableau).getByText("30/03/2026")).toBeTruthy();
    expect((document.querySelector('[aria-live="polite"]') as HTMLElement).textContent).toBe("Tableau affiché");
    fireEvent.click(screen.getByRole("button", { name: "Afficher le graphique" }));
    expect(screen.getByRole("img", { name: /Questions par jour/ })).toBeTruthy();
    expect((document.querySelector('[aria-live="polite"]') as HTMLElement).textContent).toBe("Graphique affiché");
  });

  it("clavier : boutons radio natifs, bouton de bascule et tableau atteignables au focus", async () => {
    await ouvrir();
    const groupe = screen.getByRole("radiogroup", { name: "Période" });
    const radios = within(groupe).getAllByRole("radio") as HTMLInputElement[];
    expect(radios.map((r) => r.type)).toEqual(["radio", "radio"]);
    expect(new Set(radios.map((r) => r.name)).size).toBe(1);
    expect(groupe.querySelectorAll("label")[0].className).toContain("min-h-touch");
    const bouton = screen.getByRole("button", { name: "Afficher en tableau" });
    bouton.focus();
    expect(document.activeElement).toBe(bouton);
    fireEvent.click(bouton);
    const tableau = screen.getByRole("table");
    expect(tableau.getAttribute("tabindex")).toBe("0");
    tableau.focus();
    expect(document.activeElement).toBe(tableau);
  });

  it("jour unique : un seul marqueur, aucune ligne", async () => {
    await ouvrir(donnees({ serie_questions: [{ jour: "2026-03-30", n: 4 }] }));
    const svg = screen.getByRole("img", { name: /Questions par jour/ });
    expect(svg.querySelectorAll("circle")).toHaveLength(1);
    expect(svg.querySelectorAll("polyline")).toHaveLength(0);
  });
});

describe("tableau de bord : activité récente", () => {
  it("les Documents récents avec badge de statut, nom, date relative et lien vers le détail", async () => {
    await ouvrir();
    expect(screen.getByRole("heading", { level: 2, name: "Activité récente des documents" })).toBeTruthy();
    const liste = screen.getByRole("list", { name: "Derniers documents modifiés" });
    const liens = within(liste).getAllByRole("link");
    expect(liens).toHaveLength(2);
    expect(liens[0].getAttribute("href")).toBe(`/admin/documents/${ID(1)}`);
    expect(within(liens[0]).getByText("Cours de cryptographie.pdf").getAttribute("title")).toBe("Cours de cryptographie.pdf");
    expect(liens[0].querySelector('[data-statut="termine"]')).not.toBeNull();
    expect(liens[1].querySelector('[data-statut="echec"]')).not.toBeNull();
    expect(within(liens[0]).getByText("04/03/2020")).toBeTruthy();
    expect(liens[0].querySelector("time")?.getAttribute("datetime")).toBe("2020-03-04T10:00:00Z");
  });

  it("un nom de Document contenant du HTML est affiché comme texte, jamais interprété", async () => {
    await ouvrir();
    expect(screen.getByText("<img src=x onerror=alert(1)>")).toBeTruthy();
    expect(document.querySelector("img")).toBeNull();
  });

  it("aucune activité d'Étudiant individuelle : ni adresse ni identifiant de compte dans la page", async () => {
    await ouvrir();
    await waitFor(() => expect(screen.getAllByRole("group")).toHaveLength(4));
    expect(document.body.textContent).not.toMatch(/@/);
  });
});
