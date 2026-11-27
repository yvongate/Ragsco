import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { DocumentListe } from "@/lib/documents/api";
import { messagePourEchec } from "@/lib/messages";
import { PastilleContenuSuspect } from "./pastille-contenu-suspect";
import { TableauDocuments } from "./tableau-documents";

afterEach(cleanup);

function doc(n: number, suspect: boolean): DocumentListe {
  return {
    id: `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`,
    nom: `Document ${n}`,
    format: "pdf",
    taille_octets: 2048,
    matiere: "Réseaux",
    categorie: "cours",
    description: null,
    importe_le: "2026-11-13T10:00:00Z",
    contenu_suspect: suspect,
    statut: "termine",
    progression: null,
    code_erreur: null,
  } as DocumentListe;
}

const rendre = (documents: DocumentListe[]) =>
  render(
    <TableauDocuments documents={documents} tri="nom" sens="asc" surTri={() => {}} relancer={async () => ({ ok: true })} />,
  );

describe("PastilleContenuSuspect", () => {
  it("icône triangle-alert masquée, libellé visible, couleur warning sur fond neutre, jamais l'accent", () => {
    const { container } = render(<PastilleContenuSuspect />);
    const pastille = screen.getByText("Contenu suspect détecté");
    expect(pastille.className).toContain("text-warning");
    expect(pastille.className).toContain("bg-surface");
    expect(pastille.className).not.toMatch(/accent/);
    const svg = container.querySelector("svg");
    expect(svg?.getAttribute("aria-hidden")).toBe("true");
    expect(svg?.getAttribute("class")).toContain("lucide-triangle-alert");
    expect(pastille.className).not.toContain("hidden");
  });

  it("nom accessible : le libellé seul, sans doublon", () => {
    render(<PastilleContenuSuspect />);
    expect(screen.getAllByText("Contenu suspect détecté")).toHaveLength(1);
    expect(screen.getByText("Contenu suspect détecté").textContent).toBe("Contenu suspect détecté");
  });
});

describe("pastille dans le tableau et la liste compacte", () => {
  it("présente seulement sur la ligne dont contenu_suspect est vrai", () => {
    rendre([doc(1, true), doc(2, false)]);
    const lignes = screen.getAllByTestId("ligne-document");
    expect(within(lignes[0]).getByText("Contenu suspect détecté")).toBeTruthy();
    expect(within(lignes[1]).queryByText("Contenu suspect détecté")).toBeNull();
    expect(screen.getAllByText("Contenu suspect détecté")).toHaveLength(1);
  });

  it("dans la cellule de statut, donc aussi en liste compacte, sans masquage responsive", () => {
    rendre([doc(1, true)]);
    const pastille = screen.getByText("Contenu suspect détecté");
    const cellule = pastille.closest('[role="cell"]');
    expect(cellule).not.toBeNull();
    expect(within(cellule as HTMLElement).getByText("Terminé")).toBeTruthy();
    for (let n: HTMLElement | null = pastille; n && n !== cellule; n = n.parentElement) {
      expect(n.className).not.toMatch(/hidden|max-\[/);
    }
  });
});

describe("messages d'échec", () => {
  it("VISION_INDISPONIBLE : message par code, vouvoiement", () => {
    const m = messagePourEchec("VISION_INDISPONIBLE");
    expect(m).toBe("La lecture des pages par l'analyse d'image est indisponible. Relancez l'indexation dans un instant.");
  });
  it("AUCUN_TEXTE : ni texte ni description exploitable", () => {
    expect(messagePourEchec("AUCUN_TEXTE")).toContain("description exploitable");
  });
  it("IA_CREDIT_EPUISE : crédit épuisé, recharger puis relancer", () => {
    expect(messagePourEchec("IA_CREDIT_EPUISE")).toBe(
      "Le crédit du fournisseur d'IA est épuisé. Rechargez le crédit, puis relancez l'indexation.",
    );
  });
});
