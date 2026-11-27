import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const envoyerDocument = vi.fn();
const listerMatieres = vi.fn();
vi.mock("@/lib/documents/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/documents/api")>()),
  envoyerDocument: (...a: unknown[]) => envoyerDocument(...a),
  listerMatieres: (...a: unknown[]) => listerMatieres(...a),
}));
const signalerConnexionExpiree = vi.fn();
vi.mock("@/lib/auth/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/auth/session")>()),
  signalerConnexionExpiree: (...a: unknown[]) => signalerConnexionExpiree(...a),
}));

import { ErreurImport, TAILLE_MAX_OCTETS } from "@/lib/documents/api";
import { LIMITE_FICHIERS_PAR_LOT } from "@/lib/documents/lot";
import { FormulaireImport } from "./formulaire-import";

const MATIERES = [
  { id: "m1", nom: "Réseaux" },
  { id: "m2", nom: "Systèmes" },
];
const doc = (nom: string, extra: Record<string, unknown> = {}) => ({
  id: "123e4567-e89b-12d3-a456-426614174000",
  nom,
  format: "pdf",
  taille_octets: 4096,
  matiere: "Réseaux",
  categorie: "cours",
  description: null,
  importe_le: "2026-11-13T10:00:00Z",
  statut: "en_attente",
  ...extra,
});

const onImporte = vi.fn();
const onFinLot = vi.fn();
const onFermer = vi.fn();

function pdf(nom = "Cours TCP.pdf", taille?: number): File {
  const f = new File(["%PDF-1.7"], nom, { type: "application/pdf" });
  if (taille !== undefined) Object.defineProperty(f, "size", { value: taille });
  return f;
}

function pointeur(fin: boolean) {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: (media: string) => ({
      matches: fin && media === "(pointer: fine)",
      media,
      addEventListener: () => {},
      removeEventListener: () => {},
    }),
  });
}

async function monter(props: Partial<React.ComponentProps<typeof FormulaireImport>> = {}) {
  const rendu = render(<FormulaireImport onImporte={onImporte} onFinLot={onFinLot} onFermer={onFermer} {...props} />);
  await waitFor(() => expect(listerMatieres).toHaveBeenCalled());
  await act(async () => {});
  return rendu;
}
const champFichier = () => document.querySelector<HTMLInputElement>('input[type="file"]')!;
const choisir = (...fichiers: File[]) => fireEvent.change(champFichier(), { target: { files: fichiers } });
const ligne = (nom: string) => screen.getByRole("group", { name: nom });
const lignes = () => screen.queryAllByRole("listitem");
const bouton = (nom: RegExp | string = /^Importer/) => screen.getByRole("button", { name: nom }) as HTMLButtonElement;
function remplir(nomFichier: string, matiere = "Réseaux", categorie = "cours") {
  const l = within(ligne(nomFichier));
  fireEvent.change(l.getByLabelText("Matière"), { target: { value: matiere } });
  fireEvent.change(l.getByLabelText("Catégorie"), { target: { value: categorie } });
}

// Envois pilotés à la main : chaque appel est mémorisé, résolu ou rejeté par le test.
function envoisManuels() {
  const envois: {
    donnees: { fichier: File; nom: string; matiere: string; categorie: string };
    options: { signal: AbortSignal; surProgression: (n: number) => void; sansRedirection?: boolean };
    resolve: (d: unknown) => void;
    reject: (e: unknown) => void;
  }[] = [];
  envoyerDocument.mockImplementation(
    (donnees: never, options: never) =>
      new Promise((resolve, reject) => {
        envois.push({ donnees, options, resolve, reject });
      }),
  );
  return envois;
}

function depot(elements: { kind?: string; fichier?: File; dossier?: boolean }[]) {
  const fichiers = elements.filter((e) => e.fichier).map((e) => e.fichier!);
  return {
    dataTransfer: {
      types: elements.some((e) => (e.kind ?? "file") === "file") ? ["Files"] : ["text/plain"],
      files: fichiers,
      dropEffect: "none",
      items: elements.map((e) => ({
        kind: e.kind ?? "file",
        webkitGetAsEntry: () => ((e.kind ?? "file") === "file" ? { isDirectory: !!e.dossier, isFile: !e.dossier } : null),
        getAsFile: () => e.fichier ?? null,
      })),
    },
  };
}

beforeEach(() => {
  pointeur(false);
  listerMatieres.mockResolvedValue(MATIERES);
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe("FormulaireImport : champs d'une ligne", () => {
  it("libellés explicites, sélection multiple de PDF, saisie à 16 px, « Importer » désactivé", async () => {
    await monter();
    expect(screen.getByText("Choisir des fichiers")).toBeTruthy();
    const f = champFichier();
    expect(f.getAttribute("accept")).toBe(".pdf,application/pdf");
    expect(f.multiple).toBe(true);
    choisir(pdf());
    const l = within(ligne("Cours TCP.pdf"));
    expect(l.getByLabelText("Nom")).toBeTruthy();
    expect(l.getByLabelText("Matière")).toBeTruthy();
    expect(l.getByLabelText("Catégorie")).toBeTruthy();
    expect(l.getByLabelText("Description (facultative)")).toBeTruthy();
    expect(l.getByLabelText("Nom").className).toContain("input");
    expect(bouton().getAttribute("aria-disabled")).toBe("true");
    expect(bouton().disabled).toBe(true);
  });

  it("catégories : six valeurs de l'API", async () => {
    await monter();
    choisir(pdf());
    const valeurs = within(within(ligne("Cours TCP.pdf")).getByLabelText("Catégorie"))
      .getAllByRole("option")
      .map((o) => (o as HTMLOptionElement).value);
    expect(valeurs).toEqual(["", "cours", "td", "tp", "examen", "ancien_sujet", "support_complementaire"]);
  });

  it("pré-remplit le nom sans extension, modifiable ; un nom effacé reste vide", async () => {
    await monter();
    choisir(pdf("Réseaux S1.pdf"));
    const nom = within(ligne("Réseaux S1.pdf")).getByLabelText("Nom") as HTMLInputElement;
    expect(nom.value).toBe("Réseaux S1");
    fireEvent.change(nom, { target: { value: "Mon nom" } });
    expect(nom.value).toBe("Mon nom");
  });

  it("« Importer N documents » : actif quand une ligne valide est complète", async () => {
    await monter();
    choisir(pdf());
    expect(bouton().disabled).toBe(true);
    remplir("Cours TCP.pdf");
    expect(bouton().disabled).toBe(false);
    expect(bouton().textContent).toBe("Importer 1 document");
    fireEvent.change(within(ligne("Cours TCP.pdf")).getByLabelText("Nom"), { target: { value: "  " } });
    expect(bouton().disabled).toBe(true);
  });

  it("erreur associée au champ obligatoire vide (aria-describedby, aria-invalid)", async () => {
    await monter();
    choisir(pdf());
    const l = within(ligne("Cours TCP.pdf"));
    fireEvent.change(l.getByLabelText("Nom"), { target: { value: "" } });
    fireEvent.blur(l.getByLabelText("Nom"));
    expect(l.getByLabelText("Nom").getAttribute("aria-invalid")).toBe("true");
    const id = l.getByLabelText("Nom").getAttribute("aria-describedby")!;
    expect(document.getElementById(id)?.textContent).toContain("Saisissez un nom.");
    fireEvent.blur(l.getByLabelText("Catégorie"));
    const categorie = l.getByLabelText("Catégorie");
    expect(categorie.getAttribute("aria-invalid")).toBe("true");
    expect(document.getElementById(categorie.getAttribute("aria-describedby")!)?.textContent).toContain(
      "Choisissez une catégorie.",
    );
  });

  it("Matière existante : envoyée par son nom ; l'import d'une seule ligne referme le formulaire", async () => {
    await monter();
    envoyerDocument.mockResolvedValue(doc("Cours TCP"));
    choisir(pdf());
    remplir("Cours TCP.pdf");
    fireEvent.click(bouton());
    await waitFor(() => expect(onImporte).toHaveBeenCalledWith(doc("Cours TCP")));
    expect(envoyerDocument.mock.calls[0][0]).toMatchObject({ nom: "Cours TCP", matiere: "Réseaux", categorie: "cours" });
    expect(envoyerDocument.mock.calls[0][1]).toMatchObject({ sansRedirection: true });
    await waitFor(() => expect(onFermer).toHaveBeenCalled());
    expect(onFinLot).toHaveBeenCalledWith({ importes: 1, echecs: 0 });
  });

  it("Matière nouvelle : « Créer une matière » ouvre un champ de saisie", async () => {
    await monter();
    envoyerDocument.mockResolvedValue(doc("Cours TCP"));
    choisir(pdf());
    const l = within(ligne("Cours TCP.pdf"));
    fireEvent.change(l.getByLabelText("Catégorie"), { target: { value: "td" } });
    fireEvent.change(l.getByLabelText("Matière"), { target: { value: "__creer__" } });
    expect(bouton().disabled).toBe(true);
    fireEvent.change(l.getByLabelText("Nom de la nouvelle matière"), { target: { value: "  Cryptographie " } });
    fireEvent.click(bouton());
    await waitFor(() => expect(onImporte).toHaveBeenCalled());
    expect(envoyerDocument.mock.calls[0][0]).toMatchObject({ matiere: "Cryptographie", categorie: "td" });
  });

  it("description limitée à 500 caractères avec compteur", async () => {
    await monter();
    choisir(pdf());
    const zone = within(ligne("Cours TCP.pdf")).getByLabelText("Description (facultative)") as HTMLTextAreaElement;
    expect(zone.maxLength).toBe(500);
    expect(screen.getByText("0 / 500 caractères")).toBeTruthy();
    fireEvent.change(zone, { target: { value: "a".repeat(500) } });
    expect(screen.getByText("500 / 500 caractères")).toBeTruthy();
  });

  it("liste des matières indisponible : message, création toujours possible", async () => {
    listerMatieres.mockRejectedValue(new Error("x"));
    await monter();
    choisir(pdf());
    expect(await screen.findByText("La liste des matières n'a pas pu être chargée.")).toBeTruthy();
    expect(screen.getByRole("option", { name: "Créer une matière" })).toBeTruthy();
  });

  it("« Retirer » supprime la ligne (cible de 44 px)", async () => {
    await monter();
    choisir(pdf("a.pdf"), pdf("b.pdf"));
    expect(lignes()).toHaveLength(2);
    const retirer = screen.getByRole("button", { name: "Retirer : a.pdf" });
    expect(retirer.className).toContain("min-h-touch");
    fireEvent.click(retirer);
    expect(lignes()).toHaveLength(1);
    expect(screen.queryByRole("group", { name: "a.pdf" })).toBeNull();
  });
});

describe("FormulaireImport : plusieurs fichiers, matière et catégorie communes", () => {
  it("une ligne par fichier choisi, dans l'ordre", async () => {
    await monter();
    choisir(pdf("a.pdf"), pdf("b.pdf"), pdf("c.pdf"));
    expect(lignes().map((l) => l.querySelector("[role=group]")?.getAttribute("aria-label"))).toEqual(["a.pdf", "b.pdf", "c.pdf"]);
    expect(bouton(/^Importer/).textContent).toBe("Importer des documents");
  });

  it("la case n'apparaît qu'à partir de deux lignes et renseigne seulement les lignes encore vides", async () => {
    await monter();
    choisir(pdf("a.pdf"));
    expect(screen.queryByRole("checkbox")).toBeNull();
    choisir(pdf("b.pdf"), pdf("c.pdf"));
    remplir("a.pdf", "Réseaux", "td");
    remplir("c.pdf", "Systèmes", "examen");
    fireEvent.click(screen.getByRole("checkbox", { name: "Appliquer la Matière et la Catégorie du premier fichier à tous" }));
    const valeur = (nom: string, champ: string) => (within(ligne(nom)).getByLabelText(champ) as HTMLSelectElement).value;
    expect(valeur("b.pdf", "Matière")).toBe("Réseaux");
    expect(valeur("b.pdf", "Catégorie")).toBe("td");
    // La ligne déjà renseignée n'est pas écrasée.
    expect(valeur("c.pdf", "Matière")).toBe("Systèmes");
    expect(valeur("c.pdf", "Catégorie")).toBe("examen");
    // Un fichier ajouté ensuite reçoit aussi la Matière et la Catégorie du premier.
    choisir(pdf("d.pdf"));
    expect(valeur("d.pdf", "Matière")).toBe("Réseaux");
    expect(valeur("d.pdf", "Catégorie")).toBe("td");
  });
});

describe("FormulaireImport : contrôles locaux par ligne", () => {
  it("fichier de 25 Mo + 1 octet refusé sans envoi ; 25 Mo accepté ; les autres lignes ne sont pas bloquées", async () => {
    await monter();
    choisir(pdf("ok.pdf"), pdf("gros.pdf", TAILLE_MAX_OCTETS + 1), pdf("limite.pdf", TAILLE_MAX_OCTETS));
    remplir("ok.pdf");
    remplir("gros.pdf");
    remplir("limite.pdf");
    expect(within(ligne("gros.pdf")).getByRole("alert").textContent).toContain("Fichier trop volumineux (25 Mo maximum).");
    expect(within(ligne("limite.pdf")).queryByRole("alert")).toBeNull();
    expect(within(ligne("ok.pdf")).queryByRole("alert")).toBeNull();
    expect(bouton().textContent).toBe("Importer 2 documents");
    envoyerDocument.mockImplementation((d: { nom: string }) => Promise.resolve(doc(d.nom)));
    fireEvent.click(bouton());
    await waitFor(() => expect(onFinLot).toHaveBeenCalled());
    expect(envoyerDocument).toHaveBeenCalledTimes(2);
    expect(envoyerDocument.mock.calls.map((a) => a[0].fichier.name)).toEqual(["ok.pdf", "limite.pdf"]);
  });

  it.each(["cours.docx", "cours.pptx", "cours.doc", "cours.ppt", "COURS.DOCX", "Cours.Pptx"])(
    "extension de %s refusée dès la sélection, sans appel serveur, saisie conservée",
    async (nomFichier) => {
      await monter();
      choisir(pdf(nomFichier));
      remplir(nomFichier);
      fireEvent.change(within(ligne(nomFichier)).getByLabelText("Nom"), { target: { value: "Mon nom" } });
      const alerte = within(ligne(nomFichier)).getByRole("alert");
      expect(alerte.textContent).toContain("Convertissez ce fichier en PDF avant l'import.");
      expect(alerte.querySelector("svg")).not.toBeNull();
      expect(bouton().disabled).toBe(true);
      expect(envoyerDocument).not.toHaveBeenCalled();
      expect(listerMatieres).toHaveBeenCalledTimes(1);
      expect(onFermer).not.toHaveBeenCalled();
      expect((within(ligne(nomFichier)).getByLabelText("Nom") as HTMLInputElement).value).toBe("Mon nom");
      expect((within(ligne(nomFichier)).getByLabelText("Matière") as HTMLSelectElement).value).toBe("Réseaux");
    },
  );

  it.each(["notes.txt", "docx", "archive.xlsx", "cours.docx.zip"])("%s : « Format non pris en charge. »", async (nomFichier) => {
    await monter();
    choisir(pdf(nomFichier));
    const alerte = within(ligne(nomFichier)).getByRole("alert");
    expect(alerte.textContent).toContain("Format non pris en charge.");
    expect(alerte.textContent).not.toContain("Convertissez");
  });

  it("cours.docx.pdf : aucun refus local", async () => {
    await monter();
    choisir(pdf("cours.docx.pdf"));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("même nom et même taille déjà dans le lot : « Ce fichier est déjà dans la liste. » sur la seconde ligne seulement", async () => {
    await monter();
    choisir(pdf("a.pdf"), pdf("a.pdf"), pdf("a.pdf", 99));
    const groupes = screen.getAllByRole("group", { name: "a.pdf" });
    expect(groupes).toHaveLength(3);
    expect(within(groupes[0]).queryByRole("alert")).toBeNull();
    expect(within(groupes[1]).getByRole("alert").textContent).toContain("Ce fichier est déjà dans la liste.");
    expect(within(groupes[2]).queryByRole("alert")).toBeNull(); // autre taille : pas un doublon
    // Retirer l'original rend la copie valide.
    fireEvent.click(screen.getAllByRole("button", { name: "Retirer : a.pdf" })[0]);
    expect(screen.queryAllByRole("alert")).toHaveLength(0);
  });
});

describe("FormulaireImport : dépôt (pointeur fin)", () => {
  const zone = () => screen.getByRole("group", { name: "Zone de dépôt de fichiers" });

  it("pointeur grossier : aucune zone de dépôt, seulement « Choisir des fichiers »", async () => {
    await monter();
    expect(screen.queryByRole("group", { name: "Zone de dépôt de fichiers" })).toBeNull();
    expect(screen.queryByText("Glissez-déposez vos fichiers PDF ici")).toBeNull();
    expect(screen.getByText("Choisir des fichiers")).toBeTruthy();
  });

  it("zone en cadre pointillé border-strong (1,5 px, rayon lg) ; survol d'un fichier : accent-soft et texte dédié", async () => {
    pointeur(true);
    await monter();
    expect(zone().className).toContain("border-dashed");
    expect(zone().className).toContain("border-[1.5px]");
    expect(zone().className).toContain("border-border-strong");
    expect(zone().className).toContain("rounded-lg");
    expect(zone().className).not.toContain("bg-accent-soft");
    fireEvent.dragEnter(zone(), depot([{ fichier: pdf() }]));
    expect(zone().className).toContain("bg-accent-soft");
    expect(screen.getByText("Déposez vos fichiers ici")).toBeTruthy();
    fireEvent.dragLeave(zone());
    expect(zone().className).not.toContain("bg-accent-soft");
    expect(screen.getByText("Glissez-déposez vos fichiers PDF ici")).toBeTruthy();
  });

  it("le glissement d'un texte ou d'un lien est ignoré : pas de survol, pas de ligne", async () => {
    pointeur(true);
    await monter();
    fireEvent.dragEnter(zone(), depot([{ kind: "string" }]));
    expect(zone().className).not.toContain("bg-accent-soft");
    fireEvent.drop(zone(), depot([{ kind: "string" }]));
    expect(lignes()).toHaveLength(0);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("dépôt de plusieurs fichiers : même résultat que « Choisir des fichiers »", async () => {
    pointeur(true);
    await monter();
    fireEvent.drop(zone(), depot([{ fichier: pdf("a.pdf") }, { fichier: pdf("b.pdf") }]));
    expect(lignes()).toHaveLength(2);
    const parDepot = lignes().map((l) => l.textContent);
    cleanup();
    await monter();
    choisir(pdf("a.pdf"), pdf("b.pdf"));
    expect(lignes().map((l) => l.textContent)).toEqual(parDepot);
  });

  it("le même fichier déposé deux fois : deux lignes, la seconde signalée", async () => {
    pointeur(true);
    await monter();
    fireEvent.drop(zone(), depot([{ fichier: pdf("a.pdf") }]));
    fireEvent.drop(zone(), depot([{ fichier: pdf("a.pdf") }]));
    expect(lignes()).toHaveLength(2);
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(screen.getByRole("alert").textContent).toContain("Ce fichier est déjà dans la liste.");
  });

  it("un dossier est ignoré avec son message, les fichiers voisins sont gardés ; un élément non fichier est ignoré", async () => {
    pointeur(true);
    await monter();
    fireEvent.drop(
      zone(),
      depot([{ fichier: pdf("a.pdf") }, { fichier: pdf("dossier"), dossier: true }, { kind: "string" }, { fichier: pdf("b.pdf") }]),
    );
    expect(lignes()).toHaveLength(2);
    expect(screen.queryByRole("group", { name: "dossier" })).toBeNull();
    expect(screen.getByRole("alert").textContent).toContain("Les dossiers ne sont pas pris en charge. Déposez des fichiers.");
  });

  it("dossier seul : aucune ligne, message affiché", async () => {
    pointeur(true);
    await monter();
    fireEvent.drop(zone(), depot([{ fichier: pdf("dossier"), dossier: true }]));
    expect(lignes()).toHaveLength(0);
    expect(screen.getByRole("alert").textContent).toContain("Les dossiers ne sont pas pris en charge.");
  });

  it("limite de 10 fichiers : les fichiers en trop sont refusés avec le message", async () => {
    pointeur(true);
    await monter();
    const douze = Array.from({ length: 12 }, (_, i) => ({ fichier: pdf(`f${i + 1}.pdf`) }));
    fireEvent.drop(zone(), depot(douze));
    expect(LIMITE_FICHIERS_PAR_LOT).toBe(10);
    expect(lignes()).toHaveLength(10);
    expect(screen.queryByRole("group", { name: "f11.pdf" })).toBeNull();
    expect(screen.getByRole("alert").textContent).toContain("Vous pouvez importer 10 fichiers à la fois.");
    // Déjà 10 lignes : tout nouveau fichier est refusé.
    choisir(pdf("encore.pdf"));
    expect(lignes()).toHaveLength(10);
    expect(screen.getByRole("alert").textContent).toContain("Vous pouvez importer 10 fichiers à la fois.");
  });

  it("dépôt initial (état vide de la page) : les lignes sont déjà là", async () => {
    await monter({ depotInitial: { fichiers: [pdf("a.pdf"), pdf("b.pdf")], dossiers: 1 } });
    expect(lignes()).toHaveLength(2);
    expect(screen.getByRole("alert").textContent).toContain("Les dossiers ne sont pas pris en charge.");
  });
});

describe("FormulaireImport : envois séquentiels", () => {
  async function preparer(...noms: string[]) {
    const envois = envoisManuels();
    await monter();
    choisir(...noms.map((n) => pdf(n)));
    for (const n of noms) remplir(n);
    return envois;
  }

  it("un seul envoi à la fois, dans l'ordre ; progression par ligne ; lignes réussies retirées en fin de lot", async () => {
    const envois = await preparer("a.pdf", "b.pdf", "c.pdf");
    fireEvent.click(bouton());
    await waitFor(() => expect(envois).toHaveLength(1));
    expect(envois[0].donnees.fichier.name).toBe("a.pdf");
    expect(screen.getAllByText("En attente d'envoi")).toHaveLength(2);

    const barre = screen.getByRole("progressbar", { name: "Envoi de a.pdf : 0 %" });
    expect(barre.getAttribute("aria-valuemin")).toBe("0");
    expect(barre.getAttribute("aria-valuemax")).toBe("100");
    act(() => envois[0].options.surProgression(40));
    const mise = screen.getByRole("progressbar", { name: "Envoi de a.pdf : 40 %" });
    expect(mise.getAttribute("aria-valuenow")).toBe("40");
    const rempli = mise.firstElementChild as HTMLElement;
    expect(rempli.style.getPropertyValue("--progression")).toBe("40%");
    expect(rempli.getAttribute("style")).not.toContain("width");
    expect(bouton().disabled).toBe(true);

    await act(async () => envois[0].resolve(doc("a")));
    expect(within(ligne("a.pdf")).getByText("Importé")).toBeTruthy();
    expect(onImporte).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(envois).toHaveLength(2));
    expect(envois[1].donnees.fichier.name).toBe("b.pdf");
    expect(envoyerDocument).toHaveBeenCalledTimes(2); // jamais deux envois simultanés
    await act(async () => envois[1].resolve(doc("b")));
    await waitFor(() => expect(envois).toHaveLength(3));
    expect(onFinLot).not.toHaveBeenCalled();
    await act(async () => envois[2].resolve(doc("c")));
    await waitFor(() => expect(onFinLot).toHaveBeenCalledTimes(1));
    expect(onFinLot).toHaveBeenCalledWith({ importes: 3, echecs: 0 });
    expect(lignes()).toHaveLength(0);
    expect(onFermer).toHaveBeenCalledTimes(1);
  });

  it("l'échec d'une ligne n'interrompt pas les suivantes : la ligne en erreur reste, le formulaire reste ouvert", async () => {
    const envois = await preparer("a.pdf", "b.pdf", "c.pdf");
    fireEvent.click(bouton());
    await waitFor(() => expect(envois).toHaveLength(1));
    await act(async () => envois[0].resolve(doc("a")));
    await waitFor(() => expect(envois).toHaveLength(2));
    await act(async () => envois[1].reject(new ErreurImport("FICHIER_REFUSE", 422)));
    await waitFor(() => expect(envois).toHaveLength(3));
    await act(async () => envois[2].resolve(doc("c")));
    await waitFor(() => expect(onFinLot).toHaveBeenCalledWith({ importes: 2, echecs: 1 }));
    expect(lignes()).toHaveLength(1);
    expect(within(ligne("b.pdf")).getByRole("alert").textContent).toContain("Ce fichier n'a pas pu être accepté.");
    expect(onFermer).not.toHaveBeenCalled();
    // Saisie conservée.
    expect((within(ligne("b.pdf")).getByLabelText("Matière") as HTMLSelectElement).value).toBe("Réseaux");
  });

  it("« Réessayer » ne renvoie que la ligne concernée, jamais un fichier déjà importé", async () => {
    const envois = await preparer("a.pdf", "b.pdf", "c.pdf");
    fireEvent.click(bouton());
    for (let i = 0; i < 3; i++) {
      await waitFor(() => expect(envois).toHaveLength(i + 1));
      await act(async () =>
        i === 1 ? envois[i].reject(new ErreurImport("SERVICE_INDISPONIBLE", 503)) : envois[i].resolve(doc(`f${i}`)),
      );
    }
    await waitFor(() => expect(onFinLot).toHaveBeenCalledTimes(1));
    const alerte = within(ligne("b.pdf")).getByRole("alert");
    expect(alerte.textContent).toContain("Le service est momentanément indisponible.");
    fireEvent.click(within(alerte).getByRole("button", { name: "Réessayer : b.pdf" }));
    await waitFor(() => expect(envois).toHaveLength(4));
    expect(envois[3].donnees.fichier.name).toBe("b.pdf");
    expect(envois[3].donnees).toMatchObject({ nom: "b", matiere: "Réseaux", categorie: "cours" });
    await act(async () => envois[3].resolve(doc("b")));
    await waitFor(() => expect(onFinLot).toHaveBeenCalledTimes(2));
    expect(onFinLot).toHaveBeenLastCalledWith({ importes: 1, echecs: 0 });
    expect(envoyerDocument).toHaveBeenCalledTimes(4); // a.pdf et c.pdf n'ont jamais été renvoyés
    expect(onFermer).toHaveBeenCalledTimes(1);
  });

  it("le bouton général ne renvoie pas les refus définitifs ni les fichiers importés", async () => {
    const envois = await preparer("a.pdf", "b.pdf", "c.pdf");
    fireEvent.click(bouton());
    const issues = [
      () => envois[0].resolve(doc("a")),
      () => envois[1].reject(new ErreurImport("SERVICE_INDISPONIBLE", 503)),
      () => envois[2].reject(new ErreurImport("FICHIER_REFUSE", 422)),
    ];
    for (let i = 0; i < 3; i++) {
      await waitFor(() => expect(envois).toHaveLength(i + 1));
      await act(async () => issues[i]());
    }
    await waitFor(() => expect(onFinLot).toHaveBeenCalledTimes(1));
    expect(bouton().textContent).toBe("Importer 1 document");
    fireEvent.click(bouton());
    await waitFor(() => expect(envois).toHaveLength(4));
    expect(envois[3].donnees.fichier.name).toBe("b.pdf");
    expect(within(ligne("c.pdf")).queryByRole("button", { name: /Réessayer/ })).toBeNull();
  });

  it("double clic : un seul lot démarre", async () => {
    const envois = await preparer("a.pdf");
    fireEvent.click(bouton());
    fireEvent.click(bouton());
    expect(envoyerDocument).toHaveBeenCalledTimes(1);
    expect(envois).toHaveLength(1);
    expect(bouton().disabled).toBe(true);
  });

  it("avertissement du navigateur tant que des envois sont en cours, pas après", async () => {
    const envois = await preparer("a.pdf");
    const avant = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(avant);
    expect(avant.defaultPrevented).toBe(false);
    fireEvent.click(bouton());
    await waitFor(() => expect(envois).toHaveLength(1));
    const pendant = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(pendant);
    expect(pendant.defaultPrevented).toBe(true);
    await act(async () => envois[0].resolve(doc("a")));
    await waitFor(() => expect(onFinLot).toHaveBeenCalled());
    const apres = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(apres);
    expect(apres.defaultPrevented).toBe(false);
  });

  it("sans réponse du serveur après l'envoi : « Réveil du serveur… » au bout de 8 s, sans rejeu automatique", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const envois = await preparer("a.pdf");
    fireEvent.click(bouton());
    await waitFor(() => expect(envois).toHaveLength(1));
    act(() => envois[0].options.surProgression(100));
    expect(screen.queryByText(/Réveil du serveur…/)).toBeNull();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(8_100);
    });
    expect(screen.getByText(/Réveil du serveur…/)).toBeTruthy();
    expect(envoyerDocument).toHaveBeenCalledTimes(1);
    await act(async () => envois[0].reject(new ErreurImport("SERVICE_INDISPONIBLE", 0)));
    expect(screen.queryByText(/Réveil du serveur…/)).toBeNull();
    expect(within(ligne("a.pdf")).getByRole("button", { name: "Réessayer : a.pdf" })).toBeTruthy();
    expect(envoyerDocument).toHaveBeenCalledTimes(1);
  });

  it("envoi annulé à la sortie de page ; « Annuler » abandonne l'envoi et ferme", async () => {
    const envois = await preparer("a.pdf");
    fireEvent.click(bouton());
    await waitFor(() => expect(envois).toHaveLength(1));
    expect(envois[0].options.signal.aborted).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Annuler" }));
    expect(envois[0].options.signal.aborted).toBe(true);
    expect(onFermer).toHaveBeenCalled();
    cleanup();
    const envois2 = await preparer("b.pdf");
    fireEvent.click(bouton());
    await waitFor(() => expect(envois2).toHaveLength(1));
    cleanup();
    expect(envois2[0].options.signal.aborted).toBe(true);
  });
});

async function lotDeux() {
  const envois = envoisManuels();
  const rendu = await monter();
  choisir(pdf("a.pdf"), pdf("b.pdf"));
  remplir("a.pdf");
  remplir("b.pdf");
  fireEvent.click(bouton());
  await waitFor(() => expect(envois).toHaveLength(1));
  await act(async () => envois[0].resolve(doc("a")));
  await waitFor(() => expect(envois).toHaveLength(2));
  return { envois, rendu };
}

describe("FormulaireImport : relecture 2.9", () => {
  const zone = () => screen.getByRole("group", { name: "Zone de dépôt de fichiers" });

  it("« Appliquer à tous » : une nouvelle Matière tapée caractère par caractère arrive entière sur les autres lignes", async () => {
    await monter();
    choisir(pdf("a.pdf"), pdf("b.pdf"));
    fireEvent.click(screen.getByRole("checkbox"));
    const premiere = within(ligne("a.pdf"));
    fireEvent.change(premiere.getByLabelText("Matière"), { target: { value: "__creer__" } });
    let saisie = "";
    for (const c of "Réseaux") {
      saisie += c;
      fireEvent.change(premiere.getByLabelText("Nom de la nouvelle matière"), { target: { value: saisie } });
    }
    const autre = within(ligne("b.pdf"));
    expect((autre.getByLabelText("Matière") as HTMLSelectElement).value).toBe("__creer__");
    expect((autre.getByLabelText("Nom de la nouvelle matière") as HTMLInputElement).value).toBe("Réseaux");
    // Une saisie propre à la ligne cible n'est plus écrasée.
    fireEvent.change(autre.getByLabelText("Nom de la nouvelle matière"), { target: { value: "Autre" } });
    fireEvent.change(premiere.getByLabelText("Nom de la nouvelle matière"), { target: { value: "Réseaux 2" } });
    expect((autre.getByLabelText("Nom de la nouvelle matière") as HTMLInputElement).value).toBe("Autre");
  });

  it("annuler en plein lot : le bilan des documents déjà importés est annoncé avant l'abandon", async () => {
    const { envois } = await lotDeux();
    fireEvent.click(screen.getByRole("button", { name: "Annuler" }));
    expect(onFinLot).toHaveBeenCalledTimes(1);
    expect(onFinLot).toHaveBeenCalledWith({ importes: 1, echecs: 0 });
    expect(envois[1].options.signal.aborted).toBe(true);
    expect(onFermer).toHaveBeenCalled();
    expect(screen.queryByRole("group", { name: "a.pdf" })).toBeNull();
  });

  it("démontage en plein lot : bilan annoncé une seule fois", async () => {
    const { rendu } = await lotDeux();
    rendu.unmount();
    expect(onFinLot).toHaveBeenCalledTimes(1);
    expect(onFinLot).toHaveBeenCalledWith({ importes: 1, echecs: 0 });
  });

  it("retrait d'une ligne : focus sur la suivante, sinon la précédente, sinon « Choisir des fichiers »", async () => {
    await monter();
    choisir(pdf("a.pdf"), pdf("b.pdf"), pdf("c.pdf"));
    fireEvent.click(screen.getByRole("button", { name: "Retirer : a.pdf" }));
    expect(document.activeElement).toBe(ligne("b.pdf"));
    fireEvent.click(screen.getByRole("button", { name: "Retirer : c.pdf" }));
    expect(document.activeElement).toBe(ligne("b.pdf"));
    fireEvent.click(screen.getByRole("button", { name: "Retirer : b.pdf" }));
    expect(document.activeElement).toBe(champFichier());
  });

  it("au lancement du lot, le focus va au conteneur de statut (jamais sur body)", async () => {
    const envois = envoisManuels();
    await monter();
    choisir(pdf("a.pdf"));
    remplir("a.pdf");
    bouton().focus();
    fireEvent.click(bouton());
    await waitFor(() => expect(envois).toHaveLength(1));
    expect(document.activeElement).not.toBe(document.body);
    expect(document.activeElement?.textContent).toBe("Import en cours…");
    expect(document.activeElement?.getAttribute("tabindex")).toBe("-1");
  });

  it("dépôt manqué : un fichier lâché à côté n'est pas ouvert par le navigateur ; nettoyé au démontage", async () => {
    pointeur(true);
    const { unmount } = await monter();
    expect(fireEvent.dragOver(document.body, depot([{ fichier: pdf() }]))).toBe(false);
    expect(fireEvent.drop(document.body, depot([{ fichier: pdf() }]))).toBe(false);
    expect(fireEvent.dragOver(document.body, depot([{ kind: "string" }]))).toBe(true);
    unmount();
    expect(fireEvent.drop(document.body, depot([{ fichier: pdf() }]))).toBe(true);
  });

  it("dépôt pendant un envoi : avis « Attendez la fin de l'envoi en cours. », aucune ligne ajoutée", async () => {
    pointeur(true);
    const envois = envoisManuels();
    await monter();
    choisir(pdf("a.pdf"));
    remplir("a.pdf");
    fireEvent.click(bouton());
    await waitFor(() => expect(envois).toHaveLength(1));
    fireEvent.drop(zone(), depot([{ fichier: pdf("b.pdf") }]));
    expect(screen.getByRole("alert").textContent).toContain("Attendez la fin de l'envoi en cours.");
    expect(lignes()).toHaveLength(1);
  });

  it("l'avis est réannoncé à chaque dépôt, vidé par un retrait et par une sélection sans avis", async () => {
    pointeur(true);
    await monter();
    fireEvent.drop(zone(), depot(Array.from({ length: 11 }, (_, i) => ({ fichier: pdf(`f${i}.pdf`) }))));
    const premier = screen.getByRole("alert").firstElementChild;
    fireEvent.drop(zone(), depot([{ fichier: pdf("encore.pdf") }]));
    expect(screen.getByRole("alert").firstElementChild).not.toBe(premier);
    fireEvent.click(screen.getByRole("button", { name: "Retirer : f0.pdf" }));
    expect(screen.queryByRole("alert")).toBeNull();
    choisir(pdf("ok.pdf"));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("rechoisir le même fichier via l'input : une seconde ligne, signalée comme doublon", async () => {
    await monter();
    choisir(pdf("a.pdf"));
    choisir(pdf("a.pdf"));
    expect(screen.getAllByRole("group", { name: "a.pdf" })).toHaveLength(2);
    expect(screen.getByRole("alert").textContent).toContain("Ce fichier est déjà dans la liste.");
    expect(champFichier().value).toBe("");
  });

  it("retrait de la ligne 1 puis revalidation du doublon : la copie est envoyée", async () => {
    envoyerDocument.mockImplementation((d: { nom: string }) => Promise.resolve(doc(d.nom)));
    await monter();
    choisir(pdf("a.pdf"), pdf("a.pdf"));
    for (const g of screen.getAllByRole("group", { name: "a.pdf" })) {
      fireEvent.change(within(g).getByLabelText("Matière"), { target: { value: "Réseaux" } });
      fireEvent.change(within(g).getByLabelText("Catégorie"), { target: { value: "cours" } });
    }
    expect(bouton().textContent).toBe("Importer 1 document");
    fireEvent.click(screen.getAllByRole("button", { name: "Retirer : a.pdf" })[0]);
    expect(screen.queryByRole("alert")).toBeNull();
    fireEvent.click(bouton());
    await waitFor(() => expect(onFinLot).toHaveBeenCalledWith({ importes: 1, echecs: 0 }));
    expect(envoyerDocument).toHaveBeenCalledTimes(1);
  });

  it("limite : pendant une suspension, les lignes importées ne comptent pas dans les 10", async () => {
    envoyerDocument.mockImplementation((d: { fichier: File }) =>
      d.fichier.name === "f9.pdf"
        ? Promise.reject(new ErreurImport("CONNEXION_EXPIREE", 401))
        : Promise.resolve(doc(d.fichier.name)),
    );
    await monter();
    choisir(...Array.from({ length: 10 }, (_, i) => pdf(`f${i}.pdf`)));
    for (let i = 0; i < 10; i++) remplir(`f${i}.pdf`);
    fireEvent.click(bouton());
    await screen.findByText(/Votre connexion a expiré/);
    choisir(pdf("nouveau.pdf"));
    expect(lignes()).toHaveLength(11);
    expect(screen.queryByText("Vous pouvez importer 10 fichiers à la fois.")).toBeNull();
  });
});

describe("FormulaireImport : suspension sur CONNEXION_EXPIREE", () => {
  it("le lot est suspendu, lignes et saisies conservées, « Se reconnecter » proposé ; la reprise ne renvoie pas le fichier importé", async () => {
    const envois = envoisManuels();
    await monter();
    choisir(pdf("a.pdf"), pdf("b.pdf"), pdf("c.pdf"));
    for (const n of ["a.pdf", "b.pdf", "c.pdf"]) remplir(n);
    fireEvent.change(within(ligne("c.pdf")).getByLabelText("Nom"), { target: { value: "Nom saisi" } });
    fireEvent.click(bouton());
    await waitFor(() => expect(envois).toHaveLength(1));
    await act(async () => envois[0].resolve(doc("a")));
    await waitFor(() => expect(envois).toHaveLength(2));
    await act(async () => envois[1].reject(new ErreurImport("CONNEXION_EXPIREE", 401)));

    expect(envoyerDocument).toHaveBeenCalledTimes(2); // c.pdf n'est pas envoyé
    expect(onFinLot).not.toHaveBeenCalled();
    expect(onFermer).not.toHaveBeenCalled();
    expect(lignes()).toHaveLength(3);
    expect(within(ligne("a.pdf")).getByText("Importé")).toBeTruthy();
    expect((within(ligne("c.pdf")).getByLabelText("Nom") as HTMLInputElement).value).toBe("Nom saisi");
    const alerte = screen.getByText(/Votre connexion a expiré/).closest("[role=alert]") as HTMLElement;
    expect(alerte).toBeTruthy();
    expect(screen.queryByRole("progressbar")).toBeNull();

    fireEvent.click(within(alerte).getByRole("button", { name: "Se reconnecter" }));
    expect(signalerConnexionExpiree).toHaveBeenCalledTimes(1);

    // Reprise sur place (session renouvelée par ailleurs) : seuls b.pdf et c.pdf repartent.
    expect(bouton().textContent).toBe("Importer 2 documents");
    fireEvent.click(bouton());
    await waitFor(() => expect(envois).toHaveLength(3));
    expect(envois[2].donnees.fichier.name).toBe("b.pdf");
    await act(async () => envois[2].resolve(doc("b")));
    await waitFor(() => expect(envois).toHaveLength(4));
    expect(envois[3].donnees.fichier.name).toBe("c.pdf");
    await act(async () => envois[3].resolve(doc("c")));
    await waitFor(() => expect(onFinLot).toHaveBeenCalledWith({ importes: 3, echecs: 0 }));
    expect(lignes()).toHaveLength(0);
  });
});

describe("FormulaireImport : erreurs par code", () => {
  async function echouer(erreur: ErreurImport) {
    await monter();
    envoyerDocument.mockRejectedValue(erreur);
    choisir(pdf());
    remplir("Cours TCP.pdf");
    fireEvent.click(bouton());
    await waitFor(() => expect(within(ligne("Cours TCP.pdf")).getByRole("alert")).toBeTruthy());
    return within(ligne("Cours TCP.pdf")).getByRole("alert");
  }

  it.each([
    [413, "FICHIER_TROP_VOLUMINEUX", "Fichier trop volumineux (25 Mo maximum)."],
    [415, "FORMAT_NON_PRIS_EN_CHARGE", "Format non pris en charge."],
    [422, "FICHIER_REFUSE", "Ce fichier n'a pas pu être accepté."],
  ])("%i %s : message dans la ligne avec icône, saisie conservée, pas de « Réessayer »", async (statut, code, message) => {
    const alerte = await echouer(new ErreurImport(code, statut));
    expect(alerte.textContent).toContain(message);
    expect(alerte.querySelector("svg")).not.toBeNull();
    expect(within(alerte).queryByRole("button")).toBeNull();
    expect(onFermer).not.toHaveBeenCalled();
    expect((within(ligne("Cours TCP.pdf")).getByLabelText("Nom") as HTMLInputElement).value).toBe("Cours TCP");
    expect((within(ligne("Cours TCP.pdf")).getByLabelText("Matière") as HTMLSelectElement).value).toBe("Réseaux");
  });

  it.each(["docx", "pptx"])("415 avec format_detecte %s : message de conversion", async (format) => {
    const alerte = await echouer(new ErreurImport("FORMAT_NON_PRIS_EN_CHARGE", 415, undefined, format));
    expect(alerte.textContent).toContain("Convertissez ce fichier en PDF avant l'import.");
    expect(alerte.textContent).not.toContain("Format non pris en charge.");
    expect(alerte.querySelector("svg")).not.toBeNull();
  });

  it("415 sans détail ou avec un autre format : « Format non pris en charge. »", async () => {
    const alerte = await echouer(new ErreurImport("FORMAT_NON_PRIS_EN_CHARGE", 415, undefined, "xlsx"));
    expect(alerte.textContent).toContain("Format non pris en charge.");
    expect(alerte.textContent).not.toContain("Convertissez");
  });

  it("le détail format_detecte ne change pas le message d'un autre code", async () => {
    const alerte = await echouer(new ErreurImport("FICHIER_REFUSE", 422, undefined, "docx"));
    expect(alerte.textContent).toContain("Ce fichier n'a pas pu être accepté.");
  });

  it("409 DOUBLON : message et lien « Voir le document existant » vers le détail", async () => {
    const id = "123e4567-e89b-12d3-a456-426614174000";
    const alerte = await echouer(new ErreurImport("DOUBLON", 409, id));
    expect(alerte.textContent).toContain("Ce document a déjà été importé.");
    expect(within(alerte).getByRole("link", { name: "Voir le document existant" }).getAttribute("href")).toBe(
      `/admin/documents/${id}`,
    );
  });

  it("409 DOCUMENT_EN_SUPPRESSION : message dédié, aucun lien vers un document invisible, « Réessayer » possible", async () => {
    const alerte = await echouer(new ErreurImport("DOCUMENT_EN_SUPPRESSION", 409));
    expect(alerte.textContent).toContain("Ce document est en cours de suppression. Réessayez dans un instant.");
    expect(within(alerte).queryByRole("link")).toBeNull();
    expect(within(alerte).getByRole("button", { name: "Réessayer : Cours TCP.pdf" })).toBeTruthy();
  });

  it("409 DOUBLON avec identifiant invalide : aucun lien", async () => {
    const alerte = await echouer(new ErreurImport("DOUBLON", 409, "../../x"));
    expect(within(alerte).queryByRole("link")).toBeNull();
  });

  it("503 : formulaire ouvert, « Réessayer » relance sans perte de saisie", async () => {
    const alerte = await echouer(new ErreurImport("SERVICE_INDISPONIBLE", 503));
    expect(alerte.textContent).toContain("Le service est momentanément indisponible.");
    envoyerDocument.mockResolvedValue(doc("Cours TCP"));
    fireEvent.click(within(alerte).getByRole("button", { name: /^Réessayer/ }));
    await waitFor(() => expect(onImporte).toHaveBeenCalledWith(doc("Cours TCP")));
    expect(envoyerDocument).toHaveBeenCalledTimes(2);
    expect(envoyerDocument.mock.calls[1][0]).toMatchObject({ nom: "Cours TCP", matiere: "Réseaux" });
  });

  it("autre erreur : message générique, jamais le message du serveur", async () => {
    const alerte = await echouer(new ErreurImport("QUELQUE_CHOSE", 500));
    expect(alerte.textContent).toContain("Quelque chose s'est mal passé.");
  });
});
