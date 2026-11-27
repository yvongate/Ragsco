import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi } from "@/lib/api/client";

const supprimerDocument = vi.fn();
const listerDocuments = vi.fn();
const listerMatieres = vi.fn();
const obtenirDocument = vi.fn();
vi.mock("@/lib/documents/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/documents/api")>()),
  supprimerDocument: (...a: unknown[]) => supprimerDocument(...a),
  listerDocuments: (...a: unknown[]) => listerDocuments(...a),
  listerMatieres: (...a: unknown[]) => listerMatieres(...a),
  obtenirDocument: (...a: unknown[]) => obtenirDocument(...a),
}));
const push = vi.fn();
vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(""),
  useRouter: () => ({ push }),
}));

import type { DocumentDetail } from "@/lib/documents/api";
import { retirerToastDiffere } from "@/lib/documents/toast-differe";
import { ActionSupprimer } from "./action-supprimer";
import { PageDetailDocument } from "./page-detail-document";
import { PageDocuments } from "./page-documents";

const ID = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const doc = (n: number, statut = "termine") => ({
  id: ID(n),
  nom: `Document ${n}`,
  format: "pdf",
  taille_octets: 2048 * n,
  matiere: "Réseaux",
  categorie: "cours",
  description: null,
  importe_le: "2026-11-13T10:00:00Z",
  contenu_suspect: false,
  statut,
  progression: null,
  code_erreur: null,
});
const fiche = (statut = "termine"): DocumentDetail =>
  ({
    ...doc(1, statut),
    nb_pages: 10,
    matiere_id: ID(99),
    fin_le: null,
    nb_passages_en_quarantaine: 0,
  }) as DocumentDetail;

beforeEach(() => {
  listerMatieres.mockResolvedValue([]);
  retirerToastDiffere();
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const dialogue = () => screen.getByRole("alertdialog", { name: "Supprimer ce document ?" });

describe("ActionSupprimer : dialogue", () => {
  const monter = (surSupprime = vi.fn()) => {
    render(<ActionSupprimer id={ID(1)} nom="Cours" surSupprime={surSupprime} />);
    return surSupprime;
  };

  it("texte, focus initial sur « Annuler », « Supprimer » à droite en bouton de danger", () => {
    monter();
    fireEvent.click(screen.getByRole("button", { name: "Supprimer" }));
    const d = dialogue();
    expect(within(d).getByText("Le fichier et son index seront retirés ; cette action est irréversible.")).toBeTruthy();
    const boutons = within(d).getAllByRole("button");
    expect(boutons.map((b) => b.textContent)).toEqual(["Annuler", "Supprimer"]);
    expect(boutons[1].className).toContain("bg-danger");
    expect(document.activeElement).toBe(boutons[0]);
  });

  it("rendu sous document.body (portail), hors de la ligne et de son contexte d'empilement", () => {
    listerDocuments.mockResolvedValue({ items: [doc(1)], next_cursor: null });
    render(<PageDocuments />);
    return screen.findByRole("table", { name: "Liste des documents" }).then(() => {
      fireEvent.click(screen.getByRole("button", { name: "Supprimer : Document 1" }));
      const d = dialogue();
      expect(d.closest('[role="row"]')).toBeNull();
      expect(d.closest('[role="table"]')).toBeNull();
      expect(d.parentElement?.parentElement).toBe(document.body); // fond plein écran, enfant direct du body
      expect(within(d).getAllByRole("button").map((b) => b.textContent)).toEqual(["Annuler", "Supprimer"]);
      expect(document.activeElement).toBe(within(d).getByRole("button", { name: "Annuler" }));
      // Complément : mise en page centrée (grand écran) ou feuille du bas (mobile).
      const fond = d.parentElement as HTMLElement;
      expect(fond.className).toContain("items-end");
      expect(fond.className).toContain("min-[821px]:items-center");
    });
  });

  it("401 CONNEXION_EXPIREE pendant le dialogue : message de reconnexion, rien n'est retiré", async () => {
    supprimerDocument.mockRejectedValue(new ErreurApi("CONNEXION_EXPIREE", 401));
    const surSupprime = monter();
    fireEvent.click(screen.getByRole("button", { name: "Supprimer" }));
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Supprimer" }));
    expect((await within(dialogue()).findByRole("alert")).textContent).toBe("Votre connexion a expiré. Reconnectez-vous.");
    expect(surSupprime).not.toHaveBeenCalled();
  });

  it("après un 204 l'action est désactivée : pas de second DELETE", async () => {
    supprimerDocument.mockResolvedValue(undefined);
    const surSupprime = monter();
    const declencheur = screen.getByRole("button", { name: "Supprimer" });
    fireEvent.click(declencheur);
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Supprimer" }));
    await waitFor(() => expect(surSupprime).toHaveBeenCalledTimes(1));
    expect(declencheur.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(declencheur);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(supprimerDocument).toHaveBeenCalledTimes(1);
  });

  it("Échap et « Annuler » ferment sans effet, le focus revient au déclencheur", () => {
    const surSupprime = monter();
    const declencheur = screen.getByRole("button", { name: "Supprimer" });
    fireEvent.click(declencheur);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(declencheur);
    fireEvent.click(declencheur);
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Annuler" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(supprimerDocument).not.toHaveBeenCalled();
    expect(surSupprime).not.toHaveBeenCalled();
  });

  it("confirmation : un seul appel même sur double clic, occupé pendant la requête, puis surSupprime", async () => {
    let fin: () => void = () => {};
    supprimerDocument.mockReturnValue(new Promise<void>((r) => (fin = r)));
    const surSupprime = monter();
    fireEvent.click(screen.getByRole("button", { name: "Supprimer" }));
    const confirmer = within(dialogue()).getByRole("button", { name: "Supprimer" });
    fireEvent.click(confirmer);
    fireEvent.click(confirmer);
    expect(supprimerDocument).toHaveBeenCalledTimes(1);
    expect(supprimerDocument).toHaveBeenCalledWith(ID(1));
    expect(confirmer.getAttribute("aria-busy")).toBe("true");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.getByRole("alertdialog")).toBeTruthy(); // Échap sans effet pendant la requête
    await act(async () => fin());
    expect(surSupprime).toHaveBeenCalledWith({ introuvable: false });
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it.each([
    ["SERVICE_INDISPONIBLE", 503, "Le service est momentanément indisponible. Réessayez dans un instant."],
    ["ACCES_REFUSE", 403, "Vous n'avez pas accès à cette page."],
    ["CODE_INCONNU", 500, "Quelque chose s'est mal passé. Réessayez dans un instant."],
    ["DOCUMENT_EN_SUPPRESSION", 409, "Ce document est déjà en cours de suppression."],
  ])("erreur %s : message par code dans le dialogue, rien n'est retiré", async (code, statut, message) => {
    supprimerDocument.mockRejectedValue(new ErreurApi(code, statut));
    const surSupprime = monter();
    fireEvent.click(screen.getByRole("button", { name: "Supprimer" }));
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Supprimer" }));
    expect((await within(dialogue()).findByRole("alert")).textContent).toBe(message);
    expect(surSupprime).not.toHaveBeenCalled();
    // Réessai possible : les boutons sont de nouveau actifs.
    expect(within(dialogue()).getByRole("button", { name: "Annuler" }).getAttribute("aria-disabled")).toBeNull();
  });

  it("404 DOCUMENT_INTROUVABLE : le document n'existe plus, traité comme retiré", async () => {
    supprimerDocument.mockRejectedValue(new ErreurApi("DOCUMENT_INTROUVABLE", 404));
    const surSupprime = monter();
    fireEvent.click(screen.getByRole("button", { name: "Supprimer" }));
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Supprimer" }));
    await waitFor(() => expect(surSupprime).toHaveBeenCalledWith({ introuvable: true }));
  });
});

describe("suppression depuis le détail", () => {
  it.each(["en_attente", "en_cours", "termine", "echec"])("action disponible au statut %s", async (statut) => {
    obtenirDocument.mockResolvedValue(fiche(statut));
    render(<PageDetailDocument id={ID(1)} />);
    await screen.findByRole("heading", { level: 1 });
    const bouton = screen.getByRole("button", { name: "Supprimer" });
    expect(bouton.getAttribute("aria-disabled")).toBeNull();
    fireEvent.click(bouton);
    expect(dialogue()).toBeTruthy();
  });

  it("204 : retour à la liste et toast « Document supprimé » annoncé par la liste", async () => {
    obtenirDocument.mockResolvedValue(fiche());
    supprimerDocument.mockResolvedValue(undefined);
    render(<PageDetailDocument id={ID(1)} />);
    await screen.findByRole("heading", { level: 1 });
    fireEvent.click(screen.getByRole("button", { name: "Supprimer" }));
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Supprimer" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/admin/documents"));
    cleanup();

    listerDocuments.mockResolvedValue({ items: [doc(2)], next_cursor: null });
    render(<PageDocuments />);
    await screen.findByRole("table", { name: "Liste des documents" });
    expect(await screen.findByText("Document supprimé")).toBeTruthy();
    expect(retirerToastDiffere()).toBeNull(); // lu une seule fois
  });

  it("erreur 503 : on reste sur le détail, message dans le dialogue", async () => {
    obtenirDocument.mockResolvedValue(fiche());
    supprimerDocument.mockRejectedValue(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    render(<PageDetailDocument id={ID(1)} />);
    await screen.findByRole("heading", { level: 1 });
    fireEvent.click(screen.getByRole("button", { name: "Supprimer" }));
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Supprimer" }));
    expect((await within(dialogue()).findByRole("alert")).textContent).toContain("momentanément indisponible");
    expect(push).not.toHaveBeenCalled();
  });
});

describe("suppression depuis la liste", () => {
  it("action sur chaque ligne, quel que soit le statut ; la ligne est retirée avec le toast", async () => {
    listerDocuments.mockResolvedValue({
      items: [doc(1, "termine"), doc(2, "echec"), doc(3, "en_cours")],
      next_cursor: null,
    });
    supprimerDocument.mockResolvedValue(undefined);
    render(<PageDocuments />);
    await screen.findByRole("table", { name: "Liste des documents" });
    for (const n of [1, 2, 3]) {
      expect(screen.getByRole("button", { name: `Supprimer : Document ${n}` })).toBeTruthy();
    }
    fireEvent.click(screen.getByRole("button", { name: "Supprimer : Document 2" }));
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Supprimer" }));
    await waitFor(() => expect(screen.queryAllByTestId("ligne-document")).toHaveLength(2));
    expect(supprimerDocument).toHaveBeenCalledWith(ID(2));
    expect(screen.queryByText("Document 2")).toBeNull();
    expect(screen.getByText("Document supprimé")).toBeTruthy();
    expect(screen.queryByRole("alertdialog")).toBeNull();
    // Le focus va au titre : le bouton a disparu avec la ligne.
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1 })));
  });

  it("annuler : la ligne reste, aucun appel", async () => {
    listerDocuments.mockResolvedValue({ items: [doc(1)], next_cursor: null });
    render(<PageDocuments />);
    await screen.findByRole("table", { name: "Liste des documents" });
    fireEvent.click(screen.getByRole("button", { name: "Supprimer : Document 1" }));
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Annuler" }));
    expect(supprimerDocument).not.toHaveBeenCalled();
    expect(screen.queryAllByTestId("ligne-document")).toHaveLength(1);
  });

  it("erreur : la ligne reste, message par code dans le dialogue", async () => {
    listerDocuments.mockResolvedValue({ items: [doc(1)], next_cursor: null });
    supprimerDocument.mockRejectedValue(new ErreurApi("SERVICE_INDISPONIBLE", 503));
    render(<PageDocuments />);
    await screen.findByRole("table", { name: "Liste des documents" });
    fireEvent.click(screen.getByRole("button", { name: "Supprimer : Document 1" }));
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Supprimer" }));
    expect((await within(dialogue()).findByRole("alert")).textContent).toContain("momentanément indisponible");
    expect(screen.queryAllByTestId("ligne-document")).toHaveLength(1);
  });

  it("dernier document supprimé : l'état vide s'affiche", async () => {
    listerDocuments.mockResolvedValue({ items: [doc(1)], next_cursor: null });
    supprimerDocument.mockResolvedValue(undefined);
    render(<PageDocuments />);
    await screen.findByRole("table", { name: "Liste des documents" });
    fireEvent.click(screen.getByRole("button", { name: "Supprimer : Document 1" }));
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Supprimer" }));
    expect(await screen.findByText(/Aucun document pour le moment/)).toBeTruthy();
  });
});

describe("réponses tardives et interrogation", () => {
  it("détail : l'interrogation s'arrête dès la suppression lancée (aucun 404 trompeur)", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      obtenirDocument.mockResolvedValue(fiche("en_cours"));
      supprimerDocument.mockReturnValue(new Promise(() => {})); // requête en vol
      render(<PageDetailDocument id={ID(1)} />);
      await screen.findByRole("heading", { level: 1 });
      fireEvent.click(screen.getByRole("button", { name: "Supprimer" }));
      fireEvent.click(within(dialogue()).getByRole("button", { name: "Supprimer" }));
      const appels = obtenirDocument.mock.calls.length;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(10_000);
      });
      expect(obtenirDocument.mock.calls.length).toBe(appels);
    } finally {
      vi.useRealTimers();
    }
  });

  it("détail : si la suppression échoue, l'interrogation reprend", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      obtenirDocument.mockResolvedValue(fiche("en_cours"));
      supprimerDocument.mockRejectedValue(new ErreurApi("SERVICE_INDISPONIBLE", 503));
      render(<PageDetailDocument id={ID(1)} />);
      await screen.findByRole("heading", { level: 1 });
      fireEvent.click(screen.getByRole("button", { name: "Supprimer" }));
      fireEvent.click(within(dialogue()).getByRole("button", { name: "Supprimer" }));
      await within(dialogue()).findByRole("alert");
      const appels = obtenirDocument.mock.calls.length;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3_000);
      });
      expect(obtenirDocument.mock.calls.length).toBeGreaterThan(appels);
    } finally {
      vi.useRealTimers();
    }
  });

  it("liste : une page suivante arrivée après la suppression est ignorée (aucune ligne ressuscitée)", async () => {
    listerDocuments.mockResolvedValueOnce({ items: [doc(1), doc(2)], next_cursor: "c1" });
    let fin: (p: unknown) => void = () => {};
    listerDocuments.mockReturnValueOnce(new Promise((r) => (fin = r)));
    supprimerDocument.mockResolvedValue(undefined);
    render(<PageDocuments />);
    await screen.findByRole("table", { name: "Liste des documents" });
    fireEvent.click(screen.getByRole("button", { name: "Afficher plus" }));
    fireEvent.click(screen.getByRole("button", { name: "Supprimer : Document 1" }));
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Supprimer" }));
    await waitFor(() => expect(screen.queryByText("Document 1")).toBeNull());
    await act(async () => fin({ items: [doc(1), doc(3)], next_cursor: null }));
    expect(screen.queryByText("Document 1")).toBeNull();
    expect(screen.getByText("Document 2")).toBeTruthy();
    expect(screen.queryAllByTestId("ligne-document")).toHaveLength(1);
  });
});
