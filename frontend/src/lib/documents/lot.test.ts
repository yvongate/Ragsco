import { describe, expect, it } from "vitest";
import { resumeLot } from "@/lib/messages";
import { ajouterAuLot, contientDesFichiers, creerLigne, erreurLocale, extraireDepot, propager } from "./lot";

const pdf = (nom: string, taille?: number) => {
  const f = new File(["%PDF-"], nom);
  if (taille !== undefined) Object.defineProperty(f, "size", { value: taille });
  return f;
};

describe("resumeLot", () => {
  it.each([
    [4, 1, "4 documents importés, 1 échec"],
    [1, 0, "1 document importé"],
    [3, 0, "3 documents importés"],
    [0, 2, "Aucun document importé, 2 échecs"],
    [2, 2, "2 documents importés, 2 échecs"],
  ])("%i réussis, %i échecs : %s", (ok, ko, texte) => expect(resumeLot(ok, ko)).toBe(texte));
});

describe("dépôt", () => {
  it("contientDesFichiers : seul le type « Files » compte", () => {
    expect(contientDesFichiers({ types: ["Files"] } as unknown as DataTransfer)).toBe(true);
    expect(contientDesFichiers({ types: ["text/plain", "text/uri-list"] } as unknown as DataTransfer)).toBe(false);
    expect(contientDesFichiers(null)).toBe(false);
  });

  it("sans liste d'éléments : repli sur les fichiers", () => {
    const depot = extraireDepot({ files: [pdf("a.pdf")], types: ["Files"] } as unknown as DataTransfer);
    expect(depot.fichiers.map((f) => f.name)).toEqual(["a.pdf"]);
    expect(depot.dossiers).toBe(0);
  });
});

describe("contrôles locaux", () => {
  it("le doublon ne vise que les lignes suivantes ; Word avant la taille", () => {
    const [a, b] = [creerLigne(pdf("a.pdf")), creerLigne(pdf("a.pdf"))];
    expect(erreurLocale(a, [a, b])).toBeNull();
    expect(erreurLocale(b, [a, b])).toEqual({ code: "DOUBLON_DANS_LE_LOT" });
    const gros = creerLigne(pdf("gros.docx", 30 * 1024 * 1024));
    expect(erreurLocale(gros, [gros])).toEqual({ code: "FORMAT_NON_PRIS_EN_CHARGE", formatDetecte: "docx" });
  });
});

describe("limite et dépôt", () => {
  it("les lignes importées ne comptent pas dans la limite des nouveaux fichiers", () => {
    const lignes = Array.from({ length: 10 }, (_, i) => ({ ...creerLigne(pdf(`${i}.pdf`)), etat: "importe" as const }));
    const { lignes: suite, avis } = ajouterAuLot(lignes, { fichiers: [pdf("n.pdf")], dossiers: 0 }, false);
    expect(suite).toHaveLength(11);
    expect(avis).toEqual([]);
  });

  it("repli sur files quand les éléments ne donnent aucun fichier", () => {
    const depot = extraireDepot({
      items: [{ kind: "file", webkitGetAsEntry: () => null, getAsFile: () => null }],
      files: [pdf("a.pdf")],
      types: ["Files"],
    } as unknown as DataTransfer);
    expect(depot.fichiers.map((f) => f.name)).toEqual(["a.pdf"]);
  });
});

describe("propager", () => {
  it("ne touche ni les champs saisis à la main ni la première ligne ; suit les changements de la première", () => {
    const [a, b, c] = ["a.pdf", "b.pdf", "c.pdf"].map((n) => creerLigne(pdf(n)));
    const saisie = { ...c, matiere: "Systèmes", modifie: { matiere: true, categorie: false } };
    const lignes = propager([{ ...a, matiere: "Réseaux", categorie: "td" }, b, saisie]);
    expect(lignes[1]).toMatchObject({ matiere: "Réseaux", categorie: "td" });
    expect(lignes[2]).toMatchObject({ matiere: "Systèmes", categorie: "td" });
    const suite = propager([{ ...lignes[0], matiere: "Cryptographie" }, lignes[1], lignes[2]]);
    expect(suite[1].matiere).toBe("Cryptographie");
    expect(suite[2].matiere).toBe("Systèmes");
  });
});
