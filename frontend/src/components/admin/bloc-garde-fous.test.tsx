import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { ErreurApi } from "@/lib/api/client";

const lireStatistiques = vi.fn();
const lireGardeFous = vi.fn();
vi.mock("@/lib/admin/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/admin/api")>()),
  lireStatistiques: (...a: unknown[]) => lireStatistiques(...a),
  lireGardeFous: (...a: unknown[]) => lireGardeFous(...a),
}));

import { PageStatistiques } from "./page-statistiques";

const TITRE = "Déclenchements de garde-fous";
const STATS = {
  donnees_suffisantes: true,
  matieres: [],
  documents: [],
  documents_jamais_cites: [],
  serie_questions: [{ jour: "2026-03-30", n: 1 }],
  serie_erreurs: [{ jour: "2026-03-30", n: 0 }],
  totaux: { questions: 1, erreurs: 0 },
};

function garde(extra: Record<string, unknown> = {}, totaux: number[] = [5, 3, 4, 2]) {
  const cles = ["demandes_refusees", "tentatives_injection", "reponses_retirees", "depassements_limite_minute"];
  return {
    donnees_suffisantes: true,
    blocs: cles.map((cle, i) => ({ cle, total: totaux[i], hausse: false, rapport: null as number | null })),
    motifs_retrait: { sources_insuffisantes: 1, verification_indisponible: 2, contenu_non_conforme: 1, reponse_trop_longue: 0 },
    autres: { pii_detectee: 6, source_ecartee: 7, limite_ip: 8 },
    ...extra,
  };
}

beforeEach(() => {
  lireStatistiques.mockReset();
  lireGardeFous.mockReset();
  lireStatistiques.mockResolvedValue(STATS);
});
afterEach(cleanup);

async function ouvrir(d: unknown = garde()) {
  lireGardeFous.mockResolvedValue(d);
  render(<PageStatistiques />);
  // Le premier affichage dépasse la seconde par défaut sur une machine lente.
  return await screen.findByRole("region", { name: TITRE }, { timeout: 4000 });
}

describe("bloc Déclenchements de garde-fous : tuiles", () => {
  it("s'ajoute après « Erreurs de l'assistant » avec la phrase de confidentialité et la période de la page", async () => {
    const bloc = await ouvrir();
    const titres = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
    expect(titres.at(-2)).toBe("Erreurs de l'assistant");
    expect(titres.at(-1)).toBe(TITRE);
    expect(within(bloc).getByText("Totaux agrégés, sans contenu de question.")).toBeTruthy();
    expect(within(bloc).getByText(/30 derniers jours, jours UTC/)).toBeTruthy();
    expect(lireGardeFous).toHaveBeenCalledWith(30, expect.anything());
  });

  it("quatre tuiles de totaux nommées, sans catégorie détaillée ni identifiant", async () => {
    const bloc = await ouvrir();
    const tuiles = within(bloc).getAllByRole("group");
    expect(tuiles.map((t) => t.getAttribute("aria-label"))).toEqual([
      "Demandes refusées : 5",
      "Tentatives d'injection : 3",
      "Réponses retirées : 4",
      "Dépassements de la limite par minute : 2",
    ]);
    expect(within(bloc).getAllByTestId("valeur-tuile").map((v) => v.textContent)).toEqual(["5", "3", "4", "2"]);
    expect(bloc.textContent).not.toMatch(/sources insuffisantes|Données personnelles|Sources écartées|adresse IP/);
    expect(within(bloc).queryByTestId("hausse-inhabituelle")).toBeNull();
    expect(within(bloc).queryByText("Aucun déclenchement sur la période.")).toBeNull();
  });

  it("aucun événement : chaque tuile affiche 0 avec la mention (un zéro vrai, jamais masqué)", async () => {
    const bloc = await ouvrir(garde({}, [0, 0, 0, 0]));
    expect(within(bloc).getAllByTestId("valeur-tuile").map((v) => v.textContent)).toEqual(["0", "0", "0", "0"]);
    expect(within(bloc).getAllByText("Aucun déclenchement sur la période.")).toHaveLength(4);
  });
});

describe("bloc Déclenchements de garde-fous : hausse inhabituelle", () => {
  const avecHausse = (rapport: number | null) => {
    const d = garde({}, [20, 12, 4, 2]);
    d.blocs[1] = { cle: "tentatives_injection", total: 12, hausse: true, rapport };
    return d;
  };

  it("icône triangle-alert et libellé (jamais la couleur seule), rapport entier", async () => {
    const bloc = await ouvrir(avecHausse(4));
    const marqueur = within(bloc).getByTestId("hausse-inhabituelle");
    expect(marqueur.textContent).toBe("Hausse inhabituelle : 4 fois la moyenne des 30 derniers jours.");
    const icone = marqueur.querySelector("svg") as SVGElement;
    expect(icone.getAttribute("aria-hidden")).toBe("true");
    expect(icone.getAttribute("class")).toContain("lucide-triangle-alert");
    expect(icone.getAttribute("class")).toContain("text-warning");
    expect(marqueur.getAttribute("class")).toContain("text-ink");
    expect(bloc.innerHTML).not.toMatch(/danger|red-|role="dialog"|role="alertdialog"/);
    expect(within(bloc).getAllByTestId("hausse-inhabituelle")).toHaveLength(1);
  });

  it("moyenne nulle : libellé sans nombre", async () => {
    const bloc = await ouvrir(avecHausse(null));
    expect(within(bloc).getByTestId("hausse-inhabituelle").textContent).toBe("Hausse inhabituelle par rapport aux 30 derniers jours.");
  });

  it("le marqueur est relié à sa tuile par aria-describedby (lu avec le total)", async () => {
    const bloc = await ouvrir(avecHausse(3));
    const tuile = within(bloc).getByRole("group", { name: "Tentatives d'injection : 12" });
    const marqueur = within(bloc).getByTestId("hausse-inhabituelle");
    expect(tuile.getAttribute("aria-describedby")).toBe(marqueur.id);
    expect(marqueur.id).not.toBe("");
    expect(tuile.contains(marqueur)).toBe(true);
    for (const autre of within(bloc).getAllByRole("group")) {
      if (autre !== tuile) expect(autre.getAttribute("aria-describedby")).toBeNull();
    }
  });
});

describe("bloc Déclenchements de garde-fous : tableau alternatif, états, clavier", () => {
  it("« Afficher en tableau » liste les totaux, les motifs de retrait et les autres déclenchements", async () => {
    const bloc = await ouvrir();
    const bouton = within(bloc).getByRole("button", { name: "Afficher en tableau" });
    bouton.focus();
    expect(document.activeElement).toBe(bouton);
    fireEvent.click(bouton);
    const tableau = within(bloc).getByRole("table", { name: `${TITRE}, en tableau` });
    expect(tableau.getAttribute("tabindex")).toBe("0");
    const lignes = within(tableau)
      .getAllByTestId("ligne-alternative")
      .map((l) => (l.textContent ?? "").replace("Total : ", ""));
    expect(lignes).toEqual([
      "Demandes refusées5",
      "Tentatives d'injection3",
      "Réponses retirées4",
      "Dépassements de la limite par minute2",
      "Réponses retirées : sources insuffisantes1",
      "Réponses retirées : vérification indisponible2",
      "Réponses retirées : contenu non conforme1",
      "Réponses retirées : réponse trop longue0",
      "Données personnelles détectées6",
      "Sources écartées7",
      "Dépassements de la limite par adresse IP8",
    ]);
    expect(within(bloc).getByRole("button", { name: "Afficher le graphique" })).toBeTruthy();
    expect(within(bloc).queryAllByRole("group")).toHaveLength(0);
  });

  it("service trop récent : message unique, ni tuile ni bouton", async () => {
    const bloc = await ouvrir(garde({ donnees_suffisantes: false }));
    expect(within(bloc).getByText("Pas assez de données pour afficher ce graphique.")).toBeTruthy();
    expect(within(bloc).queryAllByRole("group")).toHaveLength(0);
    expect(within(bloc).queryByRole("button")).toBeNull();
  });

  it("la période suit le sélecteur : nouvel appel, bloc conservé sous aria-busy jusqu'à la réponse", async () => {
    const bloc = await ouvrir();
    let fin: (v: unknown) => void = () => {};
    lireGardeFous.mockReturnValue(new Promise((r) => (fin = r)));
    fireEvent.click(screen.getByRole("radio", { name: "7 jours" }));
    expect(lireGardeFous).toHaveBeenLastCalledWith(7, expect.anything());
    expect(screen.getByRole("region", { name: TITRE })).toBe(bloc);
    expect(bloc.parentElement?.getAttribute("aria-busy")).toBe("true");
    await act(async () => fin(garde({}, [9, 9, 9, 9])));
    const apres = screen.getByRole("region", { name: TITRE });
    expect(within(apres).getAllByTestId("valeur-tuile").map((v) => v.textContent)).toEqual(["9", "9", "9", "9"]);
    expect(within(apres).getByText(/7 derniers jours, jours UTC/)).toBeTruthy();
    expect(apres.parentElement?.getAttribute("aria-busy")).toBeNull();
  });

  it("erreur propre au bloc : message et Réessayer, les autres blocs restent affichés", async () => {
    lireGardeFous.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    render(<PageStatistiques />);
    expect(await screen.findByText("Les déclenchements de garde-fous n'ont pas pu être chargés.")).toBeTruthy();
    expect(screen.getByRole("heading", { level: 2, name: "Erreurs de l'assistant" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: TITRE })).toBeNull();
    lireGardeFous.mockResolvedValue(garde());
    fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
    expect(await screen.findByRole("region", { name: TITRE })).toBeTruthy();
  });

  it("types générés : aucun champ de texte, d'identifiant ni d'adresse", () => {
    const schema = readFileSync(resolve(process.cwd(), "src/lib/api/schema.ts"), "utf8");
    for (const nom of ["GardeFous", "BlocGardeFous", "MotifsRetrait", "AutresGardeFous"]) {
      const m = new RegExp(`\\n {8}${nom}: \\{([\\s\\S]*?)\\n {8}\\};`).exec(schema);
      expect(m, nom).not.toBeNull();
      const champs = Array.from((m as RegExpExecArray)[1].matchAll(/^ {12}([a-z_]+)\??:/gm)).map((c) => c[1]);
      expect(champs.length, nom).toBeGreaterThan(0);
      for (const interdit of ["email", "contenu", "titre", "resume", "session_id", "message_id", "profil_id", "question", "texte", "ip", "adresse", "id", "motif"]) {
        expect(champs, nom).not.toContain(interdit);
      }
    }
  });
});
