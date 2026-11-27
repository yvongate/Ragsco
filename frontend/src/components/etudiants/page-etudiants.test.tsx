import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi } from "@/lib/api/client";

const listerEtudiants = vi.fn();
const changerAcces = vi.fn();
vi.mock("@/lib/etudiants/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/etudiants/api")>()),
  listerEtudiants: (...a: unknown[]) => listerEtudiants(...a),
  changerAcces: (...a: unknown[]) => changerAcces(...a),
}));

import { PageEtudiants } from "./page-etudiants";

const ID = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
function compte(n: number, extra: Record<string, unknown> = {}) {
  return {
    id: ID(n),
    email: `etudiant${n}@ecole.fr`,
    nom: n % 2 ? `Nom ${n}` : null,
    actif: true,
    derniere_connexion: "2020-03-04T10:00:00Z",
    nb_questions: n * 3,
    est_administrateur: false,
    ...extra,
  };
}
const admin = compte(0, { email: "prof@ecole.fr", nom: null, est_administrateur: true, nb_questions: 0 });
const page = (items: unknown[], next: string | null = null) => ({ items, next_cursor: next });

beforeEach(() => {
  listerEtudiants.mockReset();
  changerAcces.mockReset();
});
afterEach(cleanup);

const lignes = () => screen.queryAllByTestId("ligne-etudiant");
const attendreListe = () => screen.findByRole("table", { name: "Liste des étudiants" });

describe("page Étudiants : en-tête et états", () => {
  it("texte d'en-tête sur la confidentialité, titre et champ de recherche nommé", async () => {
    listerEtudiants.mockResolvedValue(page([admin, compte(1)]));
    render(<PageEtudiants />);
    await attendreListe();
    expect(screen.getByRole("heading", { level: 1, name: "Étudiants" })).toBeTruthy();
    expect(
      screen.getByText(
        "Cette page montre l'accès et le volume d'activité. Le contenu des sessions n'est jamais visible par l'administration.",
      ),
    ).toBeTruthy();
    expect(screen.getByLabelText("Rechercher une adresse")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /ajouter|inviter|importer/i })).toBeNull(); // aucune action d'ajout
  });

  it("chargement : squelettes neutres puis liste", async () => {
    let fin: (p: unknown) => void = () => {};
    listerEtudiants.mockReturnValue(new Promise((r) => (fin = r)));
    render(<PageEtudiants />);
    expect(screen.getByRole("status", { name: "Chargement des étudiants" })).toBeTruthy();
    await act(async () => fin(page([compte(1)])));
    await attendreListe();
    expect(screen.queryByRole("status", { name: "Chargement des étudiants" })).toBeNull();
  });

  it("aucun compte hors Administrateur : état vide, sans bouton d'ajout", async () => {
    listerEtudiants.mockResolvedValue(page([admin]));
    render(<PageEtudiants />);
    expect(await screen.findByText("Aucun étudiant inscrit pour le moment.")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.queryAllByRole("button").filter((b) => /ajout|inscri|invit/i.test(b.textContent ?? ""))).toHaveLength(0);
  });

  it("recherche sans résultat : message et « Effacer la recherche » ; effacer recharge la liste", async () => {
    listerEtudiants.mockResolvedValueOnce(page([admin, compte(1)])).mockResolvedValue(page([]));
    render(<PageEtudiants />);
    await attendreListe();
    fireEvent.change(screen.getByLabelText("Rechercher une adresse"), { target: { value: "zzz" } });
    expect(await screen.findByText("Aucun étudiant ne correspond.")).toBeTruthy();
    expect(screen.queryByText("Aucun étudiant inscrit pour le moment.")).toBeNull();
    listerEtudiants.mockResolvedValue(page([admin, compte(1)]));
    const effacer = screen.getAllByRole("button", { name: "Effacer la recherche" });
    fireEvent.click(effacer[effacer.length - 1]);
    await attendreListe();
    expect((screen.getByLabelText("Rechercher une adresse") as HTMLInputElement).value).toBe("");
  });

  it("erreur de lecture : message et « Réessayer », jamais une liste vide ; Réessayer recharge", async () => {
    listerEtudiants.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    render(<PageEtudiants />);
    const alerte = await screen.findByRole("alert");
    expect(alerte.textContent).toContain("momentanément indisponible");
    expect(screen.queryByText("Aucun étudiant inscrit pour le moment.")).toBeNull();
    expect(screen.queryByRole("table")).toBeNull();
    listerEtudiants.mockResolvedValue(page([admin, compte(1)]));
    fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
    await attendreListe();
    expect(screen.queryByRole("alert")).toBeNull();
  });
});

describe("page Étudiants : tableau", () => {
  it("colonnes, adresse avec nom dessous, badges avec icône et libellé, questions, dernière connexion", async () => {
    listerEtudiants.mockResolvedValue(
      page([
        admin,
        compte(1),
        compte(2, { actif: false, derniere_connexion: null, nb_questions: 0 }),
      ]),
    );
    render(<PageEtudiants />);
    const table = await attendreListe();
    const entetes = within(table).getAllByRole("columnheader").map((e) => e.textContent?.trim());
    expect(entetes).toEqual(["Adresse", "Statut", "Dernière connexion", "Questions", "Accès"]);
    const [ligneAdmin, ligne1, ligne2] = lignes();
    expect(within(ligne1).getByText("etudiant1@ecole.fr")).toBeTruthy();
    expect(within(ligne1).getByText("Nom 1")).toBeTruthy(); // nom en `meta` dessous si connu
    expect(within(ligne2).queryByText(/^Nom /)).toBeNull();
    for (const [ligne, libelle] of [
      [ligneAdmin, "Administrateur"],
      [ligne1, "Actif"],
      [ligne2, "Désactivé"],
    ] as const) {
      const badge = within(ligne).getByText(libelle);
      expect(badge.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true"); // icône ET libellé
      expect(badge.className).toContain("bg-surface"); // fond neutre
    }
    expect(within(ligne1).getByText("2020", { exact: false })).toBeTruthy(); // date ancienne : date seule
    expect(within(ligne2).getByText("Jamais connecté")).toBeTruthy();
    expect(within(ligne1).getByText("3", { selector: "span.hidden" }).className).toBe("hidden min-[821px]:inline");
    expect(within(ligne1).getByText("3 questions")).toBeTruthy(); // liste compacte
    expect(ligne1.closest('[role="table"]')?.className).toContain("w-full");
  });

  it("mise en page : lignes de 48 px, séparateurs, sans zébrage ; liste compacte à deux niveaux sous 821 px", async () => {
    listerEtudiants.mockResolvedValue(page([admin, compte(1)]));
    render(<PageEtudiants />);
    await attendreListe();
    const ligne = lignes()[1];
    expect(ligne.className).toContain("min-[821px]:min-h-12");
    expect(ligne.className).toContain("border-b border-border");
    expect(ligne.className).not.toMatch(/even:|odd:/);
    expect(ligne.className).toContain("grid-cols-6"); // mobile : grille à six colonnes (adresse et statut, puis connexion et questions)
    expect(ligne.className).toContain("min-[821px]:grid-cols-[");
    const cellules = within(ligne).getAllByRole("cell");
    expect(cellules[0].className).toContain("col-span-4"); // adresse
    expect(cellules[1].className).toContain("col-span-2 row-start-1"); // statut sur le premier niveau
    expect(cellules[2].className).toContain("col-span-3"); // dernière connexion au second niveau
    expect(cellules[3].className).toContain("col-span-3"); // nombre de questions au second niveau
    expect(cellules[4].className).toContain("col-span-6"); // accès
    // Aucun défilement horizontal forcé : pas de largeur minimale sur la table.
    expect(document.body.innerHTML).not.toMatch(/overflow-x-auto|min-w-\[/);
  });

  it("tri sur Adresse et Dernière connexion : aria-sort, sens par défaut, requête serveur relancée", async () => {
    listerEtudiants.mockResolvedValue(page([admin, compte(1)]));
    render(<PageEtudiants />);
    const table = await attendreListe();
    expect(listerEtudiants.mock.calls[0][0]).toMatchObject({ tri: "derniere_connexion", sens: "desc", q: "" });
    const entete = (nom: string) => within(table).getByRole("columnheader", { name: new RegExp(nom) });
    expect(entete("Dernière connexion").getAttribute("aria-sort")).toBe("descending");
    fireEvent.click(screen.getByRole("button", { name: "Trier par Adresse" }));
    await waitFor(() => expect(listerEtudiants).toHaveBeenLastCalledWith(expect.objectContaining({ tri: "adresse", sens: "asc" })));
    await waitFor(() => expect(entete("Adresse").getAttribute("aria-sort")).toBe("ascending"));
    fireEvent.click(screen.getByRole("button", { name: "Trier par Adresse" }));
    await waitFor(() => expect(listerEtudiants).toHaveBeenLastCalledWith(expect.objectContaining({ tri: "adresse", sens: "desc" })));
    expect(table.querySelectorAll("[aria-sort]").length).toBeLessThanOrEqual(1);
  });

  it("recherche : saisie conservée, requête serveur après le délai, texte rogné", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      listerEtudiants.mockResolvedValue(page([admin, compte(1)]));
      render(<PageEtudiants />);
      await attendreListe();
      const champ = screen.getByLabelText("Rechercher une adresse");
      fireEvent.change(champ, { target: { value: "  élé " } });
      expect(listerEtudiants).toHaveBeenCalledTimes(1); // délai de saisie : rien n'est parti
      await act(async () => {
        await vi.advanceTimersByTimeAsync(350);
      });
      expect(listerEtudiants).toHaveBeenCalledTimes(2);
      expect(listerEtudiants.mock.calls[1][0].q).toBe("  élé ");
      expect((champ as HTMLInputElement).maxLength).toBe(100);
    } finally {
      vi.useRealTimers();
    }
  });

  it("« Afficher plus » charge la page suivante avec le curseur opaque, sans doublon", async () => {
    listerEtudiants.mockResolvedValueOnce(page([admin, compte(1)], "CURSEUR-OPAQUE")).mockResolvedValueOnce(page([compte(1), compte(2)]));
    render(<PageEtudiants />);
    await attendreListe();
    fireEvent.click(screen.getByRole("button", { name: "Afficher plus" }));
    await waitFor(() => expect(lignes()).toHaveLength(3));
    expect(listerEtudiants.mock.calls[1][0].curseur).toBe("CURSEUR-OPAQUE");
    expect(screen.queryByRole("button", { name: "Afficher plus" })).toBeNull();
  });

  it("ordre de tabulation (ordre du DOM, aucun tabindex positif) : recherche, en-têtes triables, puis un interrupteur par ligne", async () => {
    listerEtudiants.mockResolvedValue(page([admin, compte(1), compte(2)]));
    render(<PageEtudiants />);
    await attendreListe();
    const focalisables = Array.from(
      document.querySelectorAll<HTMLElement>('input, button, a[href], [tabindex]:not([tabindex="-1"])'),
    ).filter((e) => !e.closest("[aria-hidden='true']"));
    expect(focalisables.some((e) => Number(e.getAttribute("tabindex")) > 0)).toBe(false);
    const noms = focalisables.map((e) => e.getAttribute("aria-label") ?? e.getAttribute("placeholder") ?? e.textContent);
    expect(noms).toEqual([
      "Rechercher une adresse",
      "Trier par Adresse",
      "Trier par Dernière connexion",
      "Accès du compte prof@ecole.fr",
      "Accès du compte etudiant1@ecole.fr",
      "Accès du compte etudiant2@ecole.fr",
    ]);
    // L'interrupteur de l'Administrateur reste focalisable (infobulle lisible au clavier), les autres aussi.
    for (const e of focalisables.slice(3)) expect(e.getAttribute("role")).toBe("switch");
  });
});
