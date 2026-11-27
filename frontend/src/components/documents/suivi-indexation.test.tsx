import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi } from "@/lib/api/client";

const listerDocuments = vi.fn();
const listerMatieres = vi.fn();
const relancerIndexation = vi.fn();
vi.mock("@/lib/documents/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/documents/api")>()),
  listerDocuments: (...a: unknown[]) => listerDocuments(...a),
  listerMatieres: (...a: unknown[]) => listerMatieres(...a),
  relancerIndexation: (...a: unknown[]) => relancerIndexation(...a),
}));
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams("") }));

import { PageDocuments } from "./page-documents";
import { ProgressionIndexation } from "./progression-indexation";

const ID = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
function doc(n: number, extra: Record<string, unknown> = {}) {
  return {
    id: ID(n),
    nom: `Document ${n}`,
    format: "pdf",
    taille_octets: 2048,
    matiere: "Réseaux",
    categorie: "cours",
    description: null,
    importe_le: "2026-11-13T10:00:00Z",
    statut: "termine",
    progression: null,
    code_erreur: null,
    ...extra,
  };
}
const enCours = (n: number, traitees = 12, total: number | null = 40) =>
  doc(n, { statut: "en_cours", progression: { pages_total: total, pages_traitees: traitees } });
const echec = (n: number, code: string | null) => doc(n, { statut: "echec", code_erreur: code });
const page = (items: unknown[], next: string | null = null) => ({ items, next_cursor: next });
const indisponible = () => new ErreurApi("SERVICE_INDISPONIBLE", 503);

const avancer = (ms: number) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });

async function monter(items: unknown[]) {
  listerDocuments.mockResolvedValue(page(items));
  const rendu = render(<PageDocuments />);
  await avancer(0);
  return rendu;
}

function definirVisibilite(etat: "visible" | "hidden") {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => etat });
  document.dispatchEvent(new Event("visibilitychange"));
}

beforeEach(() => {
  vi.useFakeTimers();
  listerMatieres.mockResolvedValue([]);
});
afterEach(() => {
  cleanup();
  definirVisibilite("visible");
  vi.useRealTimers();
  vi.clearAllMocks();
  listerDocuments.mockReset();
  relancerIndexation.mockReset();
});

describe("barre de progression", () => {
  it("valeurs, libellé et texte « 12 / 40 pages »", async () => {
    await monter([enCours(1)]);
    const barre = screen.getByRole("progressbar");
    expect(barre.getAttribute("aria-valuenow")).toBe("12");
    expect(barre.getAttribute("aria-valuemin")).toBe("0");
    expect(barre.getAttribute("aria-valuemax")).toBe("40");
    expect(barre.getAttribute("aria-label")).toBe("Indexation de Document 1 : page 12 sur 40");
    expect(screen.getByText("12 / 40 pages")).toBeTruthy();
    expect((barre.firstElementChild as HTMLElement).style.width).toBe("30%");
  });

  it("sans total de pages : état indéterminé, aucune valeur inventée", async () => {
    await monter([enCours(1, 0, null)]);
    const barre = screen.getByRole("progressbar");
    expect(barre.hasAttribute("aria-valuenow")).toBe(false);
    expect(barre.hasAttribute("aria-valuemax")).toBe(false);
    expect(screen.queryByText(/pages$/)).toBeNull();
  });

  it("« En attente » : pas de barre", async () => {
    await monter([doc(1, { statut: "en_attente" })]);
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(screen.getByText("En attente")).toBeTruthy();
  });

  it("aucun attribut style dans le HTML rendu côté serveur", () => {
    const html = renderToString(
      <ProgressionIndexation nom="Cours" progression={{ pages_total: 40, pages_traitees: 12 }} />,
    );
    expect(html).toContain('role="progressbar"');
    expect(html).not.toContain("style=");
  });
});

describe("actualisation", () => {
  it("toutes les 2 s tant qu'un Document est actif ; la progression se met à jour", async () => {
    await monter([enCours(1)]);
    expect(listerDocuments).toHaveBeenCalledTimes(1);
    listerDocuments.mockResolvedValue(page([enCours(1, 20)]));
    await avancer(1999);
    expect(listerDocuments).toHaveBeenCalledTimes(1);
    await avancer(1);
    expect(listerDocuments).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("20");
    await avancer(2000);
    expect(listerDocuments).toHaveBeenCalledTimes(3);
  });

  it("arrêt dès qu'aucun Document n'est actif", async () => {
    await monter([enCours(1)]);
    listerDocuments.mockResolvedValue(page([doc(1)]));
    await avancer(2000);
    expect(listerDocuments).toHaveBeenCalledTimes(2);
    await avancer(30_000);
    expect(listerDocuments).toHaveBeenCalledTimes(2);
  });

  it("aucune interrogation quand rien n'est actif au chargement", async () => {
    await monter([doc(1), echec(2, "AUCUN_TEXTE")]);
    await avancer(30_000);
    expect(listerDocuments).toHaveBeenCalledTimes(1);
  });

  it("onglet caché : arrêt ; au retour, actualisation immédiate puis cadence normale", async () => {
    await monter([enCours(1)]);
    definirVisibilite("hidden");
    await avancer(20_000);
    expect(listerDocuments).toHaveBeenCalledTimes(1);
    definirVisibilite("visible");
    await avancer(0);
    expect(listerDocuments).toHaveBeenCalledTimes(2);
    await avancer(2000);
    expect(listerDocuments).toHaveBeenCalledTimes(3);
  });

  it("jamais deux requêtes d'actualisation en même temps", async () => {
    await monter([enCours(1)]);
    listerDocuments.mockReturnValue(new Promise(() => {}));
    await avancer(2000);
    expect(listerDocuments).toHaveBeenCalledTimes(2);
    await avancer(30_000);
    expect(listerDocuments).toHaveBeenCalledTimes(2);
  });

  it("réponse périmée (changement de tri) ignorée", async () => {
    await monter([enCours(1)]);
    let fin: (p: unknown) => void = () => {};
    listerDocuments.mockReturnValueOnce(new Promise((r) => (fin = r)));
    await avancer(2000); // actualisation en vol
    listerDocuments.mockResolvedValue(page([enCours(2)]));
    fireEvent.click(screen.getByRole("button", { name: "Trier par Nom" }));
    await avancer(0);
    expect(screen.getByText("Document 2")).toBeTruthy();
    await act(async () => fin(page([doc(1)])));
    expect(screen.queryByText("Document 1")).toBeNull();
    expect(screen.queryByText("Document indexé : Document 1")).toBeNull();
  });

  it("conserve tri, recherche et dépliage pendant l'actualisation", async () => {
    await monter([enCours(1), echec(2, "AUCUN_TEXTE")]);
    fireEvent.click(screen.getByRole("button", { name: /^Voir le détail de l'échec/ }));
    expect(screen.getByText("Aucun texte ni aucune description exploitable n'a pu être extrait de ce document.")).toBeTruthy();
    listerDocuments.mockResolvedValue(page([enCours(1, 30), echec(2, "AUCUN_TEXTE")]));
    await avancer(2000);
    expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("30");
    expect(screen.getByText("Aucun texte ni aucune description exploitable n'a pu être extrait de ce document.")).toBeTruthy();
    expect(listerDocuments.mock.calls.at(-1)?.[0]).toMatchObject({ tri: "importe_le", sens: "desc", q: "" });
  });

  it("nettoyage au démontage : plus aucune requête ni minuteur", async () => {
    const { unmount } = await monter([enCours(1)]);
    unmount();
    await avancer(30_000);
    expect(listerDocuments).toHaveBeenCalledTimes(1);
  });
});

describe("bandeau d'actualisation échouée", () => {
  it("liste conservée, bandeau, essais à 3, 6 puis 15 s, retiré à la première réponse", async () => {
    await monter([enCours(1)]);
    listerDocuments.mockRejectedValue(indisponible());
    await avancer(2000);
    const bandeau = screen.getByText("L'actualisation a échoué. Nouvelle tentative en cours.");
    expect(bandeau.closest("[role=status]")).toBeTruthy();
    expect(screen.getByText("Document 1")).toBeTruthy();
    expect(listerDocuments).toHaveBeenCalledTimes(2);
    await avancer(2999);
    expect(listerDocuments).toHaveBeenCalledTimes(2);
    await avancer(1);
    expect(listerDocuments).toHaveBeenCalledTimes(3);
    await avancer(5999);
    expect(listerDocuments).toHaveBeenCalledTimes(3);
    await avancer(1);
    expect(listerDocuments).toHaveBeenCalledTimes(4);
    await avancer(14_999);
    expect(listerDocuments).toHaveBeenCalledTimes(4);
    await avancer(1);
    expect(listerDocuments).toHaveBeenCalledTimes(5);
    await avancer(15_000);
    expect(listerDocuments).toHaveBeenCalledTimes(6);
    listerDocuments.mockResolvedValue(page([enCours(1, 25)]));
    await avancer(15_000);
    expect(screen.queryByText("L'actualisation a échoué. Nouvelle tentative en cours.")).toBeNull();
    expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("25");
  });
});

describe("fin d'indexation", () => {
  it("toast et annonce une seule fois ; aucun toast pour un Document déjà terminé au chargement", async () => {
    await monter([doc(2), enCours(1)]);
    expect(screen.queryByText(/Document indexé/)).toBeNull();
    listerDocuments.mockResolvedValue(page([doc(2), doc(1)]));
    await avancer(2000);
    expect(screen.getAllByText("Document indexé : Document 1")).toHaveLength(1);
    expect(screen.getAllByRole("status").some((e) => e.textContent === "Document indexé : Document 1")).toBe(true);
    const annonce = document.querySelector("[aria-live=polite]") as HTMLElement;
    expect(annonce.textContent).toBe("Indexation terminée : Document 1");
    await avancer(10_000);
    expect(screen.queryByText("Document indexé : Document 1")).toBeNull();
    expect(listerDocuments).toHaveBeenCalledTimes(2);
  });

  it("deux fins consécutives : les deux toasts passent l'un après l'autre", async () => {
    await monter([enCours(1), enCours(2)]);
    listerDocuments.mockResolvedValue(page([doc(1), doc(2)]));
    await avancer(2000);
    expect(screen.getByText("Document indexé : Document 1")).toBeTruthy();
    await avancer(4000);
    expect(screen.getByText("Document indexé : Document 2")).toBeTruthy();
  });

  it("pas de toast lors d'un changement de tri", async () => {
    await monter([enCours(1)]);
    listerDocuments.mockResolvedValue(page([doc(1)]));
    fireEvent.click(screen.getByRole("button", { name: "Trier par Nom" }));
    await avancer(0);
    expect(screen.queryByText(/Document indexé/)).toBeNull();
  });
});

describe("échec dépliable", () => {
  const CAS: [string | null, string][] = [
    ["AUCUN_TEXTE", "Aucun texte ni aucune description exploitable n'a pu être extrait de ce document."],
    ["FICHIER_ILLISIBLE", "Ce document n'a pas pu être lu. Il est peut-être corrompu ou protégé par un mot de passe."],
    ["NOMBRE_PAGES_EXCEDE", "Ce document dépasse le nombre de pages autorisé."],
    ["INDEXATION_DELAI_DEPASSE", "L'indexation a pris trop de temps et a été arrêtée."],
    ["FOURNISSEUR_IA_INDISPONIBLE", "Le service d'analyse est indisponible. Relancez l'indexation dans un instant."],
    [
      "VISION_INDISPONIBLE",
      "La lecture des pages par l'analyse d'image est indisponible. Relancez l'indexation dans un instant.",
    ],
    ["STOCKAGE_INDISPONIBLE", "Le stockage des fichiers est indisponible. Relancez l'indexation dans un instant."],
    ["ERREUR_INTERNE", "L'indexation a échoué. Relancez-la."],
    ["CODE_INCONNU", "L'indexation a échoué. Relancez-la."],
    [null, "L'indexation a échoué. Relancez-la."],
  ];

  it.each(CAS)("code %s : message par code, aria-expanded", async (code, message) => {
    await monter([echec(1, code)]);
    const bouton = screen.getByRole("button", { name: /^Voir le détail de l'échec/ });
    expect(bouton.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText(message)).toBeNull();
    fireEvent.click(bouton);
    expect(bouton.getAttribute("aria-expanded")).toBe("true");
    const panneau = document.getElementById(bouton.getAttribute("aria-controls") as string) as HTMLElement;
    expect(within(panneau).getByText(message)).toBeTruthy();
    fireEvent.click(bouton);
    expect(bouton.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText(message)).toBeNull();
  });

  it("jamais le message technique du serveur", async () => {
    await monter([{ ...echec(1, "AUCUN_TEXTE"), message: "Traceback secret" }]);
    fireEvent.click(screen.getByRole("button", { name: /^Voir le détail de l'échec/ }));
    expect(screen.queryByText(/Traceback/)).toBeNull();
  });

  it("vue compacte : le bouton de dépliage n'est pas réservé au tableau large", async () => {
    await monter([echec(1, "AUCUN_TEXTE")]);
    const bouton = screen.getByRole("button", { name: /^Voir le détail de l'échec/ });
    for (let e: HTMLElement | null = bouton; e; e = e.parentElement) {
      expect(/(^|\s)(hidden|max-\[820px\]:hidden)(\s|$)/.test(e.className)).toBe(false);
    }
  });
});

describe("relance", () => {
  async function ouvrir(items: unknown[] = [echec(1, "FOURNISSEUR_IA_INDISPONIBLE")]) {
    await monter(items);
    fireEvent.click(screen.getByRole("button", { name: /^Voir le détail de l'échec/ }));
    return screen.getByRole("button", { name: /^Relancer l'indexation/ });
  }

  it("succès : requête unique, la ligne passe à « En attente » sans rechargement", async () => {
    relancerIndexation.mockResolvedValue(doc(1, { statut: "en_attente" }));
    const bouton = await ouvrir();
    await act(async () => {
      fireEvent.click(bouton);
    });
    expect(relancerIndexation).toHaveBeenCalledTimes(1);
    expect(relancerIndexation.mock.calls[0][0]).toBe(ID(1));
    expect(screen.getByText("En attente")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Relancer l'indexation/ })).toBeNull();
    expect(listerDocuments).toHaveBeenCalledTimes(1);
    // l'interrogation reprend
    listerDocuments.mockResolvedValue(page([enCours(1, 3)]));
    await avancer(2000);
    expect(listerDocuments).toHaveBeenCalledTimes(2);
    expect(screen.getByRole("progressbar").getAttribute("aria-valuenow")).toBe("3");
  });

  it("occupé pendant la requête ; un double clic ne lance qu'une relance", async () => {
    let fin: (d: unknown) => void = () => {};
    relancerIndexation.mockReturnValue(new Promise((r) => (fin = r)));
    const bouton = await ouvrir();
    fireEvent.click(bouton);
    fireEvent.click(bouton);
    expect(bouton.getAttribute("aria-busy")).toBe("true");
    expect((bouton as HTMLButtonElement).disabled).toBe(true);
    expect(relancerIndexation).toHaveBeenCalledTimes(1);
    await act(async () => fin(doc(1, { statut: "en_attente" })));
    expect(relancerIndexation).toHaveBeenCalledTimes(1);
  });

  it("409 : message dédié puis actualisation de la ligne", async () => {
    relancerIndexation.mockRejectedValue(new ErreurApi("INDEXATION_NON_RELANCABLE", 409));
    const bouton = await ouvrir();
    listerDocuments.mockResolvedValue(page([echec(1, "FOURNISSEUR_IA_INDISPONIBLE")]));
    await act(async () => {
      fireEvent.click(bouton);
    });
    expect(screen.getByRole("alert").textContent).toBe("Cette indexation n'est pas relançable dans son état actuel.");
    expect(listerDocuments).toHaveBeenCalledTimes(2);
    expect((screen.getByRole("button", { name: /^Relancer l'indexation/ }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("409 : la ligne devenue « En cours » est actualisée", async () => {
    relancerIndexation.mockRejectedValue(new ErreurApi("INDEXATION_NON_RELANCABLE", 409));
    const bouton = await ouvrir();
    listerDocuments.mockResolvedValue(page([enCours(1)]));
    await act(async () => {
      fireEvent.click(bouton);
    });
    expect(screen.getByRole("progressbar")).toBeTruthy();
  });

  it("404 : « Ce document n'existe plus. » puis retrait de la ligne à l'actualisation", async () => {
    relancerIndexation.mockRejectedValue(new ErreurApi("DOCUMENT_INTROUVABLE", 404));
    const bouton = await ouvrir([echec(1, "AUCUN_TEXTE"), doc(2)]);
    listerDocuments.mockResolvedValue(page([doc(2)]));
    await act(async () => {
      fireEvent.click(bouton);
    });
    expect(screen.getAllByText("Ce document n'existe plus.").length).toBeGreaterThan(0);
    expect(screen.queryByText("Document 1")).toBeNull();
    expect(screen.getByText("Document 2")).toBeTruthy();
  });

  it("503 : message d'erreur du code, réessai possible", async () => {
    relancerIndexation.mockRejectedValueOnce(indisponible());
    const bouton = await ouvrir();
    await act(async () => {
      fireEvent.click(bouton);
    });
    expect(screen.getByRole("alert").textContent).toContain("Le service est momentanément indisponible.");
    expect((bouton as HTMLButtonElement).disabled).toBe(false);
    relancerIndexation.mockResolvedValue(doc(1, { statut: "en_attente" }));
    await act(async () => {
      fireEvent.click(bouton);
    });
    expect(relancerIndexation).toHaveBeenCalledTimes(2);
    expect(screen.getByText("En attente")).toBeTruthy();
  });

  it("réseau coupé : même traitement que le 503", async () => {
    relancerIndexation.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 0));
    const bouton = await ouvrir();
    await act(async () => {
      fireEvent.click(bouton);
    });
    expect(screen.getByRole("alert").textContent).toContain("momentanément indisponible");
  });
});

describe("actualisation : robustesse", () => {
  const BANDEAU = "L'actualisation a échoué. Nouvelle tentative en cours.";

  it("401 : l'interrogation s'arrête, sans bandeau", async () => {
    await monter([enCours(1)]);
    listerDocuments.mockRejectedValue(new ErreurApi("CONNEXION_EXPIREE", 401));
    await avancer(2000);
    expect(listerDocuments).toHaveBeenCalledTimes(2);
    await avancer(60_000);
    expect(listerDocuments).toHaveBeenCalledTimes(2);
    expect(screen.queryByText(BANDEAU)).toBeNull();
  });

  it("réponse ignorée : ni le bandeau ni la cadence ne changent, une actualisation est reprogrammée", async () => {
    await monter([enCours(1), echec(2, "AUCUN_TEXTE")]);
    listerDocuments.mockRejectedValue(indisponible());
    await avancer(2000);
    expect(screen.getByText(BANDEAU)).toBeTruthy();
    let fin: (p: unknown) => void = () => {};
    listerDocuments.mockReturnValueOnce(new Promise((r) => (fin = r)));
    await avancer(3000); // nouvelle tentative en vol
    expect(listerDocuments).toHaveBeenCalledTimes(3);
    fireEvent.click(screen.getByRole("button", { name: /^Voir le détail de l'échec/ }));
    relancerIndexation.mockResolvedValue(doc(2, { statut: "en_attente" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /^Relancer l'indexation/ }));
    });
    listerDocuments.mockRejectedValue(indisponible());
    await act(async () => fin(page([enCours(1), echec(2, "AUCUN_TEXTE")]))); // ignorée : ligne écrite entre-temps
    expect(screen.getByText(BANDEAU)).toBeTruthy();
    await avancer(1999);
    expect(listerDocuments).toHaveBeenCalledTimes(3);
    await avancer(1);
    expect(listerDocuments).toHaveBeenCalledTimes(4);
  });

  it("actualisation en vol pendant une relance réussie : ancien état ignoré, aucun toast périmé", async () => {
    await monter([enCours(1), echec(2, "AUCUN_TEXTE")]);
    let fin: (p: unknown) => void = () => {};
    listerDocuments.mockReturnValueOnce(new Promise((r) => (fin = r)));
    await avancer(2000);
    fireEvent.click(screen.getByRole("button", { name: /^Voir le détail de l'échec/ }));
    relancerIndexation.mockResolvedValue(doc(2, { statut: "en_attente" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /^Relancer l'indexation/ }));
    });
    expect(screen.getAllByText("En attente")).toHaveLength(1);
    await act(async () => fin(page([doc(1), echec(2, "AUCUN_TEXTE")])));
    expect(screen.getAllByText("En attente")).toHaveLength(1);
    expect(screen.queryByText(/Document indexé/)).toBeNull();
    expect(screen.queryByRole("button", { name: /^Voir le détail de l'échec/ })).toBeNull();
  });

  it("refus de relance : actualisation fraîche, bandeau et cadence même sans Document actif", async () => {
    await monter([echec(1, "AUCUN_TEXTE")]);
    fireEvent.click(screen.getByRole("button", { name: /^Voir le détail de l'échec/ }));
    relancerIndexation.mockRejectedValue(new ErreurApi("INDEXATION_NON_RELANCABLE", 409));
    listerDocuments.mockRejectedValue(indisponible());
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /^Relancer l'indexation/ }));
    });
    expect(listerDocuments).toHaveBeenCalledTimes(2);
    expect(screen.getByText(BANDEAU)).toBeTruthy();
    await avancer(2999);
    expect(listerDocuments).toHaveBeenCalledTimes(2);
    await avancer(1);
    expect(listerDocuments).toHaveBeenCalledTimes(3);
    listerDocuments.mockResolvedValue(page([echec(1, "AUCUN_TEXTE")]));
    await avancer(6000);
    expect(listerDocuments).toHaveBeenCalledTimes(4);
    expect(screen.queryByText(BANDEAU)).toBeNull();
    await avancer(30_000);
    expect(listerDocuments).toHaveBeenCalledTimes(4);
  });

  it("refus de relance avec une actualisation déjà en vol : la requête fraîche part après elle", async () => {
    await monter([enCours(1), echec(2, "AUCUN_TEXTE")]);
    let fin: (p: unknown) => void = () => {};
    listerDocuments.mockReturnValueOnce(new Promise((r) => (fin = r)));
    await avancer(2000);
    fireEvent.click(screen.getByRole("button", { name: /^Voir le détail de l'échec/ }));
    relancerIndexation.mockRejectedValue(new ErreurApi("DOCUMENT_INTROUVABLE", 404));
    listerDocuments.mockResolvedValue(page([enCours(1)]));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /^Relancer l'indexation/ }));
    });
    expect(listerDocuments).toHaveBeenCalledTimes(2); // la fraîche attend l'ancienne
    await act(async () => fin(page([enCours(1), echec(2, "AUCUN_TEXTE")])));
    expect(listerDocuments).toHaveBeenCalledTimes(3);
    expect(screen.queryByText("Document 2")).toBeNull();
  });

  it("lignes au-delà de la borne de 25 pages conservées, curseur de la dernière page chargée gardé", async () => {
    const vingt = Array.from({ length: 20 }, (_, i) => (i === 0 ? enCours(1) : doc(i + 1)));
    const dix = Array.from({ length: 10 }, (_, i) => doc(i + 21));
    listerDocuments.mockResolvedValueOnce(page(vingt, "p2")).mockResolvedValueOnce(page(dix, "p3"));
    render(<PageDocuments />);
    await avancer(0);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Afficher plus" }));
    });
    expect(lignesDoc()).toBe(30);
    let n = 0;
    listerDocuments.mockImplementation(async () => {
      n++;
      return page([n === 1 ? enCours(1, 20) : doc(n)], `c${n}`);
    });
    await avancer(2000);
    expect(n).toBe(25);
    expect(lignesDoc()).toBe(30);
    expect(screen.getByText("Document 30")).toBeTruthy();
    listerDocuments.mockReset();
    listerDocuments.mockResolvedValue(page([], null));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Afficher plus" }));
    });
    expect(listerDocuments.mock.calls[0][0]).toMatchObject({ cursor: "p3" });
  });

  it("chaque requête d'actualisation a un délai propre de 10 s", async () => {
    await monter([enCours(1)]);
    listerDocuments.mockImplementation(
      ({ signal }: { signal: AbortSignal }) =>
        new Promise((_, rejeter) => signal.addEventListener("abort", () => rejeter(signal.reason))),
    );
    await avancer(2000);
    expect(listerDocuments).toHaveBeenCalledTimes(2);
    await avancer(9999);
    expect(screen.queryByText(BANDEAU)).toBeNull();
    await avancer(1);
    expect(screen.getByText(BANDEAU)).toBeTruthy();
    await avancer(3000);
    expect(listerDocuments).toHaveBeenCalledTimes(3);
  });
});

function lignesDoc() {
  return screen.queryAllByTestId("ligne-document").length;
}

describe("annonce lecteur d'écran", () => {
  it("deux fins dans la même actualisation : les deux sont annoncées, puis la région est vidée", async () => {
    await monter([enCours(1), enCours(2)]);
    listerDocuments.mockResolvedValue(page([doc(1), doc(2)]));
    await avancer(2000);
    const region = document.querySelector("[aria-live=polite]") as HTMLElement;
    expect(region.textContent).toContain("Indexation terminée : Document 1");
    expect(region.textContent).toContain("Indexation terminée : Document 2");
    await avancer(6000);
    expect(region.textContent).toBe("");
  });
});

describe("échec dépliable : accessibilité", () => {
  it("noms accessibles avec le nom du Document, « Masquer » déplié, aria-controls seulement si rendu, aria-colspan", async () => {
    await monter([echec(1, "AUCUN_TEXTE"), echec(2, "AUCUN_TEXTE")]);
    const boutons = screen.getAllByRole("button", { name: /^Voir le détail de l'échec/ });
    expect(boutons.map((b) => b.getAttribute("aria-label"))).toEqual([
      "Voir le détail de l'échec : Document 1",
      "Voir le détail de l'échec : Document 2",
    ]);
    expect(boutons[0].textContent).toBe("Voir le détail de l'échec");
    expect(boutons[0].hasAttribute("aria-controls")).toBe(false);
    fireEvent.click(boutons[0]);
    expect(boutons[0].getAttribute("aria-label")).toBe("Masquer le détail de l'échec : Document 1");
    expect(boutons[0].textContent).toBe("Masquer le détail de l'échec");
    const panneau = document.getElementById(boutons[0].getAttribute("aria-controls") as string) as HTMLElement;
    expect(panneau).toBeTruthy();
    expect(panneau.closest("[role=cell]")?.getAttribute("aria-colspan")).toBe("7");
    expect(screen.getByRole("button", { name: "Relancer l'indexation : Document 1" }).textContent).toBe(
      "Relancer l'indexation",
    );
  });

  it("le panneau se referme quand la ligne n'est plus en échec et reste fermé après un nouvel échec", async () => {
    await monter([echec(1, "AUCUN_TEXTE")]);
    fireEvent.click(screen.getByRole("button", { name: /^Voir le détail de l'échec/ }));
    relancerIndexation.mockResolvedValue(doc(1, { statut: "en_attente" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /^Relancer l'indexation/ }));
    });
    listerDocuments.mockResolvedValue(page([echec(1, "AUCUN_TEXTE")]));
    await avancer(2000);
    const bouton = screen.getByRole("button", { name: /^Voir le détail de l'échec/ });
    expect(bouton.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByText("Aucun texte ni aucune description exploitable n'a pu être extrait de ce document.")).toBeNull();
  });
});

describe("barre de progression : cas limites", () => {
  it("largeur posée au passage de indéterminé à déterminé sans changement de pourcentage", () => {
    const { rerender } = render(
      <ProgressionIndexation nom="C" progression={{ pages_total: null, pages_traitees: 0 }} />,
    );
    rerender(<ProgressionIndexation nom="C" progression={{ pages_total: 40, pages_traitees: 0 }} />);
    const barre = screen.getByRole("progressbar");
    expect((barre.firstElementChild as HTMLElement).style.width).toBe("0%");
  });

  it("valeurs non finies : état indéterminé, jamais NaN", () => {
    render(<ProgressionIndexation nom="C" progression={{ pages_total: 40, pages_traitees: Number.NaN }} />);
    expect(screen.getByRole("progressbar").hasAttribute("aria-valuenow")).toBe(false);
    expect(document.body.innerHTML).not.toContain("NaN");
  });
});
