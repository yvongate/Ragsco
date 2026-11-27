import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi } from "@/lib/api/client";

const listerDocuments = vi.fn();
const listerMatieres = vi.fn();
const envoyerDocument = vi.fn();
vi.mock("@/lib/documents/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/documents/api")>()),
  listerDocuments: (...a: unknown[]) => listerDocuments(...a),
  listerMatieres: (...a: unknown[]) => listerMatieres(...a),
  envoyerDocument: (...a: unknown[]) => envoyerDocument(...a),
}));
let recherche = "";
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(recherche) }));

import { PageDocuments } from "./page-documents";
import { TableauDocuments } from "./tableau-documents";

const ID = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
function doc(n: number, extra: Record<string, unknown> = {}) {
  return {
    id: ID(n),
    nom: `Document ${n}`,
    format: "pdf",
    taille_octets: 2048 * n,
    matiere: n % 2 ? "Réseaux" : "Systèmes",
    categorie: "cours",
    description: null,
    importe_le: "2026-11-13T10:00:00Z",
    statut: "en_attente",
    progression: null,
    code_erreur: null,
    ...extra,
  };
}
const page = (items: unknown[], next: string | null = null) => ({ items, next_cursor: next });

beforeEach(() => {
  recherche = "";
  listerMatieres.mockResolvedValue([{ id: "m1", nom: "Réseaux" }]);
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const lignes = () => screen.queryAllByTestId("ligne-document");
const attendreListe = () => screen.findByRole("table", { name: "Liste des documents" });

describe("liste : états", () => {
  it("chargement : squelettes neutres puis liste", async () => {
    let fin: (p: unknown) => void = () => {};
    listerDocuments.mockReturnValue(new Promise((r) => (fin = r)));
    render(<PageDocuments />);
    expect(screen.getByRole("status", { name: "Chargement des documents" })).toBeTruthy();
    await act(async () => fin(page([doc(1)])));
    await attendreListe();
    expect(screen.queryByRole("status", { name: "Chargement des documents" })).toBeNull();
  });

  it("aucun document : invitation et zone d'import mise en avant ; choisir des fichiers ouvre le formulaire avec leurs lignes", async () => {
    listerDocuments.mockResolvedValue(page([]));
    render(<PageDocuments />);
    expect(
      await screen.findByText("Aucun document pour le moment. Importez le premier pour que les Étudiants puissent l'interroger."),
    ).toBeTruthy();
    // Pas de bouton d'en-tête dans l'état vide : le choix de fichiers est la mise en avant.
    expect(screen.queryByRole("button", { name: "Importer des documents" })).toBeNull();
    expect(screen.getByText("Choisir des fichiers")).toBeTruthy();
    const champ = document.querySelector<HTMLInputElement>('input[type="file"]')!;
    expect(champ.multiple).toBe(true);
    fireEvent.change(champ, { target: { files: [new File(["%PDF-"], "a.pdf"), new File(["%PDF-"], "b.pdf")] } });
    expect(screen.getByRole("heading", { name: "Importer des documents" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "a.pdf" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "b.pdf" })).toBeTruthy();
  });

  it("recherche sans résultat : message et « Effacer la recherche »", async () => {
    listerDocuments.mockResolvedValueOnce(page([doc(1)])).mockResolvedValue(page([]));
    render(<PageDocuments />);
    await attendreListe();
    fireEvent.change(screen.getByLabelText("Rechercher un document"), { target: { value: "zzz" } });
    expect(await screen.findByText("Aucun document ne correspond.")).toBeTruthy();
    listerDocuments.mockResolvedValue(page([doc(1)]));
    const effacer = screen.getAllByRole("button", { name: "Effacer la recherche" });
    fireEvent.click(effacer[effacer.length - 1]);
    await attendreListe();
    expect((screen.getByLabelText("Rechercher un document") as HTMLInputElement).value).toBe("");
  });

  it("erreur de chargement : message du code et « Réessayer »", async () => {
    listerDocuments.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    render(<PageDocuments />);
    const alerte = await screen.findByRole("alert");
    expect(alerte.textContent).toContain("Le service est momentanément indisponible.");
    listerDocuments.mockResolvedValue(page([doc(1)]));
    fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
    await attendreListe();
    expect(listerDocuments).toHaveBeenCalledTimes(2);
  });

  it("colonnes, taille formatée, date française, badge avec libellé", async () => {
    listerDocuments.mockResolvedValue(page([doc(2, { statut: "termine", taille_octets: 4 * 1024 * 1024 })]));
    render(<PageDocuments />);
    await attendreListe();
    for (const nom of ["Nom", "Matière", "Catégorie", "Format", "Taille", "Date d'import", "Statut"]) {
      expect(screen.getByRole("columnheader", { name: new RegExp(nom) })).toBeTruthy();
    }
    const ligne = lignes()[0];
    expect(within(ligne).getByText("Document 2")).toBeTruthy();
    expect(within(ligne).getByText("Cours")).toBeTruthy();
    expect(within(ligne).getByText("PDF")).toBeTruthy();
    expect(within(ligne).getByText(/4\s?Mo/)).toBeTruthy();
    expect(within(ligne).getByText("13/11/2026")).toBeTruthy();
    expect(within(ligne).getByText("Terminé")).toBeTruthy();
  });
});

describe("liste : tri", () => {
  it("tri par défaut : date d'import décroissante, aria-sort", async () => {
    listerDocuments.mockResolvedValue(page([doc(1)]));
    render(<PageDocuments />);
    await attendreListe();
    expect(listerDocuments.mock.calls[0][0]).toMatchObject({ tri: "importe_le", sens: "desc", q: "" });
    expect(screen.getByRole("columnheader", { name: /Date d'import/ }).getAttribute("aria-sort")).toBe("descending");
    expect(screen.getByRole("columnheader", { name: /Nom/ }).hasAttribute("aria-sort")).toBe(false);
  });

  it("clic sur un en-tête : tri rechargé, sens basculé, pagination réinitialisée", async () => {
    listerDocuments.mockResolvedValue(page([doc(1), doc(2)], "curseur-1"));
    render(<PageDocuments />);
    await attendreListe();
    fireEvent.click(screen.getByRole("button", { name: "Trier par Nom" }));
    await waitFor(() => expect(listerDocuments).toHaveBeenCalledTimes(2));
    expect(listerDocuments.mock.calls[1][0]).toMatchObject({ tri: "nom", sens: "asc" });
    expect(listerDocuments.mock.calls[1][0].cursor).toBeUndefined();
    await attendreListe();
    expect(screen.getByRole("columnheader", { name: /Nom/ }).getAttribute("aria-sort")).toBe("ascending");
    expect(screen.getByRole("columnheader", { name: /Date d'import/ }).hasAttribute("aria-sort")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Trier par Nom" }));
    await waitFor(() => expect(listerDocuments).toHaveBeenCalledTimes(3));
    expect(listerDocuments.mock.calls[2][0]).toMatchObject({ tri: "nom", sens: "desc" });
    await attendreListe();
    expect(screen.getByRole("columnheader", { name: /Nom/ }).getAttribute("aria-sort")).toBe("descending");
  });

  it("réponse périmée ignorée après un changement de tri", async () => {
    let ancienne: (p: unknown) => void = () => {};
    listerDocuments
      .mockReturnValueOnce(new Promise((r) => (ancienne = r)))
      .mockResolvedValue(page([doc(2, { nom: "Récent" })]));
    render(<PageDocuments />);
    // Le tableau n'existe pas encore : le tri est changé via un second chargement (recherche).
    fireEvent.change(screen.getByLabelText("Rechercher un document"), { target: { value: "a" } });
    await waitFor(() => expect(listerDocuments).toHaveBeenCalledTimes(2), { timeout: 2000 });
    await screen.findByText("Récent");
    await act(async () => ancienne(page([doc(1, { nom: "Périmé" })])));
    expect(screen.queryByText("Périmé")).toBeNull();
    expect(screen.getByText("Récent")).toBeTruthy();
  });
});

describe("liste : recherche", () => {
  it("anti-rebond : une seule requête après la pause, saisie conservée, « Effacer » visible", async () => {
    listerDocuments.mockResolvedValue(page([doc(1)]));
    render(<PageDocuments />);
    await attendreListe();
    const champ = screen.getByLabelText("Rechercher un document") as HTMLInputElement;
    fireEvent.change(champ, { target: { value: "r" } });
    fireEvent.change(champ, { target: { value: "ré" } });
    fireEvent.change(champ, { target: { value: "rés" } });
    expect(listerDocuments).toHaveBeenCalledTimes(1);
    expect(champ.value).toBe("rés");
    await waitFor(() => expect(listerDocuments).toHaveBeenCalledTimes(2), { timeout: 2000 });
    expect(listerDocuments.mock.calls[1][0]).toMatchObject({ q: "rés" });
    await attendreListe();
    expect(champ.value).toBe("rés");
    expect(screen.getByRole("button", { name: "Effacer la recherche" })).toBeTruthy();
  });
});

describe("liste : Afficher plus", () => {
  it("accumule la page suivante sans doublon, curseur transmis tel quel, bouton retiré à la fin", async () => {
    listerDocuments
      .mockResolvedValueOnce(page([doc(1), doc(2)], "Zm9vP2Jhcg=="))
      .mockResolvedValueOnce(page([doc(2), doc(3)], null));
    render(<PageDocuments />);
    await attendreListe();
    expect(lignes()).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: "Afficher plus" }));
    await waitFor(() => expect(lignes()).toHaveLength(3));
    expect(listerDocuments.mock.calls[1][0]).toMatchObject({ cursor: "Zm9vP2Jhcg==" });
    expect(screen.queryByRole("button", { name: "Afficher plus" })).toBeNull();
    expect(screen.getAllByText("Document 2")).toHaveLength(1);
  });

  it("une page tardive d'un ancien tri est ignorée", async () => {
    let tardive: (p: unknown) => void = () => {};
    listerDocuments
      .mockResolvedValueOnce(page([doc(1)], "c1"))
      .mockReturnValueOnce(new Promise((r) => (tardive = r)))
      .mockResolvedValue(page([doc(5, { nom: "Nouveau tri" })]));
    render(<PageDocuments />);
    await attendreListe();
    fireEvent.click(screen.getByRole("button", { name: "Afficher plus" }));
    fireEvent.click(screen.getByRole("button", { name: "Trier par Nom" }));
    await screen.findByText("Nouveau tri");
    await act(async () => tardive(page([doc(9, { nom: "Fantôme" })])));
    expect(screen.queryByText("Fantôme")).toBeNull();
  });
});

describe("import depuis la page", () => {
  it("le Document apparaît en tête avec « En attente », toast role=status, formulaire refermé, focus rendu", async () => {
    listerDocuments.mockResolvedValue(page([doc(1), doc(2)]));
    envoyerDocument.mockResolvedValue(doc(7, { nom: "Cours TCP" }));
    render(<PageDocuments />);
    await attendreListe();
    const declencheur = screen.getByRole("button", { name: "Importer des documents" });
    fireEvent.click(declencheur);
    await screen.findByText("Choisir des fichiers");
    const fichier = document.querySelector<HTMLInputElement>('input[type="file"]')!;
    fireEvent.change(fichier, { target: { files: [new File(["%PDF-"], "Cours TCP.pdf")] } });
    const l = within(screen.getByRole("group", { name: "Cours TCP.pdf" }));
    fireEvent.change(l.getByLabelText("Matière"), { target: { value: "Réseaux" } });
    fireEvent.change(l.getByLabelText("Catégorie"), { target: { value: "cours" } });
    fireEvent.click(screen.getByRole("button", { name: "Importer 1 document" }));
    await waitFor(() => expect(lignes()).toHaveLength(3));
    expect(within(lignes()[0]).getByText("Cours TCP")).toBeTruthy();
    expect(within(lignes()[0]).getByText("En attente")).toBeTruthy();
    // Annonce unique de fin de lot : toast et région vivante.
    await waitFor(() => expect(screen.getAllByText("1 document importé").length).toBeGreaterThan(0));
    // Une seule région lisible par un lecteur d'écran porte le message (le toast est aria-hidden).
    const lisibles = Array.from(document.querySelectorAll('[role="status"], [aria-live]')).filter((el) => {
      const copie = el.cloneNode(true) as HTMLElement;
      copie.querySelectorAll('[aria-hidden="true"]').forEach((n) => n.remove());
      return copie.textContent === "1 document importé";
    });
    expect(lisibles).toHaveLength(1);
    expect(lisibles[0].getAttribute("aria-live")).toBe("polite");
    expect(screen.getAllByText("1 document importé").some((n) => n.getAttribute("aria-hidden") === "true")).toBe(true);
    expect(screen.queryByRole("heading", { name: "Importer des documents" })).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Importer des documents" }));
  });
});

async function importer(nom = "Cours TCP") {
  fireEvent.click(screen.getByRole("button", { name: "Importer des documents" }));
  await screen.findByText("Choisir des fichiers");
  const fichier = document.querySelector<HTMLInputElement>('input[type="file"]')!;
  fireEvent.change(fichier, { target: { files: [new File(["%PDF-"], `${nom}.pdf`)] } });
  const l = within(screen.getByRole("group", { name: `${nom}.pdf` }));
  fireEvent.change(l.getByLabelText("Matière"), { target: { value: "Réseaux" } });
  fireEvent.change(l.getByLabelText("Catégorie"), { target: { value: "cours" } });
  fireEvent.click(screen.getByRole("button", { name: "Importer 1 document" }));
}

describe("import : cohérence avec la vue", () => {
  it("recherche active : le Document n'est pas inséré en tête, la première page est rechargée", async () => {
    listerDocuments.mockResolvedValue(page([doc(1)]));
    envoyerDocument.mockResolvedValue(doc(7, { nom: "Cours TCP" }));
    render(<PageDocuments />);
    await attendreListe();
    fireEvent.change(screen.getByLabelText("Rechercher un document"), { target: { value: "réseaux" } });
    await waitFor(() => expect(listerDocuments).toHaveBeenCalledTimes(2), { timeout: 2000 });
    await attendreListe();
    listerDocuments.mockResolvedValue(page([doc(1), doc(7, { nom: "Cours TCP" })]));
    await importer();
    await waitFor(() => expect(listerDocuments).toHaveBeenCalledTimes(3));
    expect(listerDocuments.mock.calls[2][0]).toMatchObject({ q: "réseaux" });
    expect(listerDocuments.mock.calls[2][0].cursor).toBeUndefined();
    await waitFor(() => expect(lignes()).toHaveLength(2));
    // Pas d'insertion forcée en tête : l'ordre est celui du serveur.
    expect(within(lignes()[0]).getByText("Document 1")).toBeTruthy();
  });

  it("tri autre que date décroissante : rechargement au lieu d'une insertion en tête", async () => {
    listerDocuments.mockResolvedValue(page([doc(1)]));
    envoyerDocument.mockResolvedValue(doc(7, { nom: "Cours TCP" }));
    render(<PageDocuments />);
    await attendreListe();
    fireEvent.click(screen.getByRole("button", { name: "Trier par Nom" }));
    await waitFor(() => expect(listerDocuments).toHaveBeenCalledTimes(2));
    await attendreListe();
    await importer();
    await waitFor(() => expect(listerDocuments).toHaveBeenCalledTimes(3));
    expect(listerDocuments.mock.calls[2][0]).toMatchObject({ tri: "nom", sens: "asc" });
  });

  it("état d'erreur : l'import recharge la liste au lieu d'insérer", async () => {
    listerDocuments.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    envoyerDocument.mockResolvedValue(doc(7, { nom: "Cours TCP" }));
    render(<PageDocuments />);
    await screen.findByRole("alert");
    listerDocuments.mockResolvedValue(page([doc(7, { nom: "Cours TCP" })]));
    await importer();
    await waitFor(() => expect(listerDocuments).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(lignes()).toHaveLength(1));
  });
});

describe("tri : liste conservée pendant le rechargement", () => {
  it("garde le tableau (aria-busy), le focus du bouton d'en-tête et pas de squelette", async () => {
    let suivant: (p: unknown) => void = () => {};
    listerDocuments
      .mockResolvedValueOnce(page([doc(1), doc(2)]))
      .mockReturnValueOnce(new Promise((r) => (suivant = r)));
    render(<PageDocuments />);
    await attendreListe();
    const bouton = screen.getByRole("button", { name: "Trier par Nom" });
    bouton.focus();
    fireEvent.click(bouton);
    await waitFor(() => expect(listerDocuments).toHaveBeenCalledTimes(2));
    expect(screen.getByRole("table", { name: "Liste des documents" }).parentElement?.getAttribute("aria-busy")).toBe("true");
    expect(lignes()).toHaveLength(2);
    expect(screen.queryByRole("status", { name: "Chargement des documents" })).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Trier par Nom" }));
    await act(async () => suivant(page([doc(2), doc(1)])));
    expect(screen.getByRole("table", { name: "Liste des documents" }).parentElement?.hasAttribute("aria-busy")).toBe(false);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Trier par Nom" }));
  });
});

describe("vue filtrée : échec d'une page suivante", () => {
  it("alerte, aucun nouvel appel automatique, « Réessayer » relance", async () => {
    recherche = `document=${ID(30)}`;
    listerDocuments
      .mockResolvedValueOnce(page([doc(1)], "c1"))
      .mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    render(<PageDocuments />);
    const alerte = await screen.findByRole("alert");
    expect(alerte).toBeTruthy();
    await new Promise((r) => setTimeout(r, 100));
    expect(listerDocuments).toHaveBeenCalledTimes(2);
    listerDocuments.mockResolvedValueOnce(page([doc(30)], null));
    fireEvent.click(screen.getByRole("button", { name: "Réessayer" }));
    await waitFor(() => expect(lignes()).toHaveLength(1));
    expect(listerDocuments).toHaveBeenCalledTimes(3);
  });

  it("squelette pendant le chargement automatique, puis « Aucun document ne correspond. » à la fin", async () => {
    recherche = `document=${ID(30)}`;
    let page2: (p: unknown) => void = () => {};
    listerDocuments
      .mockResolvedValueOnce(page([doc(1)], "c1"))
      .mockReturnValueOnce(new Promise((r) => (page2 = r)));
    render(<PageDocuments />);
    expect(await screen.findByRole("status", { name: "Chargement des documents" })).toBeTruthy();
    await act(async () => page2(page([doc(2)], null)));
    expect(await screen.findByText("Aucun document ne correspond.")).toBeTruthy();
  });

  it("chargement automatique borné à 25 pages", async () => {
    recherche = `document=${ID(999)}`;
    let n = 0;
    listerDocuments.mockImplementation(async () =>
      page(Array.from({ length: 20 }, () => doc(++n)), `c${n}`),
    );
    render(<PageDocuments />);
    expect(await screen.findByText("Aucun document ne correspond.", {}, { timeout: 5000 })).toBeTruthy();
    expect(listerDocuments).toHaveBeenCalledTimes(25);
  });
});

describe("filtre « Voir le document existant »", () => {
  it("n'affiche que ce Document, charge les pages suivantes jusqu'à le trouver", async () => {
    recherche = `document=${ID(3)}`;
    listerDocuments
      .mockResolvedValueOnce(page([doc(1), doc(2)], "c1"))
      .mockResolvedValueOnce(page([doc(3)], null));
    render(<PageDocuments />);
    await waitFor(() => expect(lignes()).toHaveLength(1));
    expect(within(lignes()[0]).getByText("Document 3")).toBeTruthy();
    expect(screen.getByText("Seul le document existant est affiché.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Afficher tous les documents" }).getAttribute("href")).toBe(
      "/admin/documents",
    );
  });

  it("identifiant qui n'est pas un UUID : ignoré", async () => {
    recherche = "document=%3Cscript%3E";
    listerDocuments.mockResolvedValue(page([doc(1), doc(2)]));
    render(<PageDocuments />);
    await attendreListe();
    expect(lignes()).toHaveLength(2);
    expect(screen.queryByText("Seul le document existant est affiché.")).toBeNull();
  });
});

describe("mise en page compacte", () => {
  it("rupture à 820/821 px : classes mobile d'abord et tabulaires à 821 px, sans défilement horizontal", () => {
    const { container } = render(
      <TableauDocuments documents={[doc(1)] as never} tri="importe_le" sens="desc" surTri={() => {}} relancer={async () => ({ ok: true })} />,
    );
    const ligne = screen.getByTestId("ligne-document");
    expect(ligne.className).toContain("grid-cols-6");
    expect(ligne.className).toContain("min-[821px]:grid-cols-[");
    // Catégorie et Format : masqués à 820 px et moins.
    expect(screen.getByText("Cours").className).toContain("hidden");
    expect(screen.getByText("Cours").className).toContain("min-[821px]:block");
    expect(screen.getByText("PDF").className).toContain("hidden");
    // Nom et statut au premier niveau, Matière, taille et date au second.
    expect(screen.getByText("Document 1").className).toContain("col-span-4");
    expect(screen.getByText("Réseaux").className).toContain("col-span-3");
    expect(container.innerHTML).not.toContain("overflow-x");
    expect(container.innerHTML).not.toContain("zebra");
    expect(ligne.className).toContain("border-b border-border");
    expect(ligne.className).toContain("min-[821px]:min-h-12");
  });
});

describe("nettoyage", () => {
  it("à la sortie de page, la requête de liste est annulée et aucun minuteur ne survit", async () => {
    let signal: AbortSignal | undefined;
    listerDocuments.mockImplementation((p: { signal: AbortSignal }) => {
      signal = p.signal;
      return new Promise(() => {});
    });
    const { unmount } = render(<PageDocuments />);
    fireEvent.change(screen.getByLabelText("Rechercher un document"), { target: { value: "x" } });
    unmount();
    expect(signal?.aborted).toBe(true);
    await new Promise((r) => setTimeout(r, 400));
    expect(listerDocuments).toHaveBeenCalledTimes(1);
  });
});
