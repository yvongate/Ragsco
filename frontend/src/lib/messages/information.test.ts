import { describe, expect, it } from "vitest";
import {
  DUREE_SAUVEGARDES_JOURS,
  PHRASE_SUPPRESSION_COMPTE,
  SUPPRESSION_COMPTE_DISPONIBLE,
  TEXTES_INFORMATION,
  texteConservation,
} from "./information";

const BASE =
  "Vos questions sont conservées jusqu'à ce que vous les supprimiez. L'administration n'y a pas accès. Pour fonctionner, Ragsco fait appel à des prestataires (réponses, recherche web, hébergement) ; les traces techniques sont masquées.";

describe("messages d'information", () => {
  it("texte de conservation : le texte de base (story 1.8) suivi de la phrase de suppression du compte (story 8.1)", () => {
    expect(SUPPRESSION_COMPTE_DISPONIBLE).toBe(true);
    expect(texteConservation()).toBe(`${BASE} ${PHRASE_SUPPRESSION_COMPTE}`);
    expect(texteConservation(false)).toBe(BASE);
    expect(texteConservation()).toContain(
      "Vous pouvez supprimer votre compte depuis les Paramètres : vos sessions disparaissent aussitôt, puis des sauvegardes sous 30 jours.",
    );
  });

  it("phrase 8.1 prête, durée lue dans la constante", () => {
    expect(DUREE_SAUVEGARDES_JOURS).toBe(30);
    expect(PHRASE_SUPPRESSION_COMPTE).toBe(
      "Vous pouvez supprimer votre compte depuis les Paramètres : vos sessions disparaissent aussitôt, puis des sauvegardes sous 30 jours.",
    );
    expect(texteConservation(true)).toBe(`${BASE} ${PHRASE_SUPPRESSION_COMPTE}`);
  });

  it("story 8.14 (AR-72) : l'encadré de première connexion et « Vos données et leur conservation » disent la conservation réellement appliquée", () => {
    expect(TEXTES_INFORMATION.texte).toContain("générées par une IA");
    expect(TEXTES_INFORMATION.lienDonnees).toBe("Vos données et leur conservation");
    const texte = texteConservation(true);
    expect(texte).toContain("conservées jusqu'à ce que vous les supprimiez");
    expect(texte).toContain("L'administration n'y a pas accès");
    expect(texte).toContain("prestataires (réponses, recherche web, hébergement)");
    expect(texte).toContain("supprimer votre compte");
    expect(texte).toContain(`sauvegardes sous ${DUREE_SAUVEGARDES_JOURS} jours`);
    // durée de sauvegarde annoncée (`sauvegarde.retention_jours` de exploitation.yaml)
    expect(DUREE_SAUVEGARDES_JOURS).toBe(30);
  });

  it("aucun point d'exclamation", () => {
    const tout = [...Object.values(TEXTES_INFORMATION), texteConservation(true)].join(" ");
    expect(tout).not.toContain("!");
  });
});
