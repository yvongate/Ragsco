import { StrictMode } from "react";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi } from "@/lib/api/client";

const lireImagePage = vi.fn();
vi.mock("@/lib/sessions/image", () => ({
  lireImagePage: (...a: unknown[]) => lireImagePage(...a),
}));

import { ContextePanneau, FournisseurPanneau } from "@/components/sources/contexte-sources";
import { PanneauExtrait } from "@/components/sources/panneau-extrait";
import type { SourceAffichee } from "@/lib/sources/presentation";

const SESSION = "00000000-0000-4000-8000-00000000000a";
const src = (ordre: number, titre: string, extra: Partial<SourceAffichee> = {}): SourceAffichee => ({
  id: `00000000-0000-4000-8000-0000000003${String(ordre).padStart(2, "0")}`,
  ordre,
  type: "cours",
  titre,
  page_ou_section: "p. 12",
  extrait: `Extrait ${titre}.`,
  partiel: false,
  matiere: "Réseaux",
  image_disponible: true,
  description_page: "Schéma de la poignée de main TCP.",
  ...extra,
});
const S1 = src(1, "Réseaux.pdf");
const S2 = src(2, "Cours_TCP.pdf", { page_ou_section: "p. 8", description_page: null });
const S3 = src(3, "Sans_image.pdf", { image_disponible: false, description_page: null });

let compteur = 0;
const creer = vi.fn();
const revoquer = vi.fn();
const blob = () => new Blob(["x"], { type: "image/webp" });

function ouvrir(sources: SourceAffichee[] = [S1, S2], sessionId: string | null = SESSION) {
  const vue = render(
    <FournisseurPanneau sessionId={sessionId}>
      <ContextePanneau.Consumer>
        {(c) => (
          <button type="button" onClick={(e) => c?.ouvrir("cle", sources, 1, e.currentTarget)}>
            ouvrir
          </button>
        )}
      </ContextePanneau.Consumer>
      <PanneauExtrait />
    </FournisseurPanneau>,
  );
  fireEvent.click(screen.getByRole("button", { name: "ouvrir" }));
  return vue;
}
const tick = () => act(() => new Promise<void>((r) => setTimeout(r, 0)));
const dialogue = () => screen.getByRole("dialog");
const agrandir = () => within(dialogue()).getByRole("button", { name: "Agrandir" });
const zone = () => screen.getByTestId("zone-image");
// L'annonce du niveau est différée (600 ms sans changement) : minuteurs factices dans les tests de zoom.
const annonce = () => screen.getByTestId("niveau-zoom").textContent;
const niveau = () => {
  act(() => {
    vi.advanceTimersByTime(700);
  });
  return annonce();
};
const image = () => screen.getByTestId("image-page-agrandie") as HTMLImageElement;

async function ouvrirAgrandi(factices = true) {
  lireImagePage.mockResolvedValue(blob());
  ouvrir();
  await tick();
  if (factices) vi.useFakeTimers();
  fireEvent.click(agrandir());
}

beforeEach(() => {
  compteur = 0;
  lireImagePage.mockReset();
  creer.mockReset().mockImplementation(() => `blob:local-${++compteur}`);
  revoquer.mockReset();
  Object.defineProperty(URL, "createObjectURL", { configurable: true, writable: true, value: creer });
  Object.defineProperty(URL, "revokeObjectURL", { configurable: true, writable: true, value: revoquer });
});
afterEach(() => {
  vi.useRealTimers();
  cleanup();
  document.documentElement.removeAttribute("data-panneau-extrait");
});

describe("image de la page", () => {
  it("charge par fetch (session et source), affiche un squelette puis l'image par une URL d'objet", async () => {
    let fin: (b: Blob) => void = () => {};
    lireImagePage.mockReturnValue(new Promise<Blob>((r) => (fin = r)));
    ouvrir();
    expect(lireImagePage).toHaveBeenCalledWith(SESSION, S1.id, expect.any(AbortSignal));
    expect(screen.getByTestId("squelette-image-page")).toBeTruthy();
    expect(screen.getByTestId("cadre-image-page").className).toContain("aspect-[4/3]");
    expect(screen.queryByTestId("image-page")).toBeNull();
    await act(async () => fin(blob()));
    const img = screen.getByTestId("image-page") as HTMLImageElement;
    expect(img.getAttribute("src")).toBe("blob:local-1");
    expect(img.getAttribute("draggable")).toBe("false");
    expect(screen.queryByTestId("squelette-image-page")).toBeNull();
    // Même cadre pour le squelette et l'image : pas de saut de mise en page.
    expect(screen.getByTestId("cadre-image-page").className).toContain("aspect-[4/3]");
    expect(screen.getByTestId("extrait").textContent).toContain("Extrait Réseaux.pdf.");
  });

  it("texte alternatif : description générée, sinon « Page N de <nom> » ; jamais montrée comme Extrait", async () => {
    lireImagePage.mockResolvedValue(blob());
    ouvrir();
    await tick();
    const alt = screen.getByTestId("image-page").getAttribute("alt");
    expect(alt).toBe("Schéma de la poignée de main TCP.");
    expect(alt).not.toMatch(/["«»]/);
    expect(within(dialogue()).queryByText("Schéma de la poignée de main TCP.")).toBeNull();
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Source suivante" }));
    await tick();
    expect(screen.getByTestId("image-page").getAttribute("alt")).toBe("Page 8 de Cours_TCP.pdf");
  });

  it("description faite de blancs : repli sur « Page N de <nom> »", async () => {
    lireImagePage.mockResolvedValue(blob());
    ouvrir([src(1, "Doc.pdf", { description_page: "   " })]);
    await tick();
    expect(screen.getByTestId("image-page").getAttribute("alt")).toBe("Page 12 de Doc.pdf");
  });

  it("image_disponible faux ou hors Session : aucune requête, aucune image", async () => {
    ouvrir([S3]);
    await tick();
    expect(lireImagePage).not.toHaveBeenCalled();
    expect(screen.queryByTestId("image-page")).toBeNull();
    expect(screen.queryByRole("button", { name: "Agrandir" })).toBeNull();
    cleanup();
    ouvrir([S1], null);
    await tick();
    expect(lireImagePage).not.toHaveBeenCalled();
  });

  it.each([
    ["404", new ErreurApi("IMAGE_INTROUVABLE", 404)],
    ["réseau", new ErreurApi("SERVICE_INDISPONIBLE", 0)],
    ["401 persistant", new ErreurApi("CONNEXION_EXPIREE", 401)],
  ])("erreur de chargement (%s) : message, panneau et Extrait intacts", async (_nom, erreur) => {
    lireImagePage.mockRejectedValue(erreur);
    ouvrir();
    await tick();
    expect(screen.getByText("L'image de la page n'est pas disponible.")).toBeTruthy();
    expect(screen.queryByTestId("image-page")).toBeNull();
    expect(screen.queryByRole("button", { name: "Agrandir" })).toBeNull();
    expect(screen.getByTestId("extrait").textContent).toContain("Extrait Réseaux.pdf.");
    expect(dialogue()).toBeTruthy();
    expect(creer).not.toHaveBeenCalled();
  });

  it("révoque l'URL d'objet à la fermeture (Échap)", async () => {
    lireImagePage.mockResolvedValue(blob());
    ouvrir();
    await tick();
    expect(revoquer).not.toHaveBeenCalled();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(revoquer).toHaveBeenCalledWith("blob:local-1");
  });

  it("annule et révoque au changement de source ; la réponse tardive est ignorée", async () => {
    let finPremiere: (b: Blob) => void = () => {};
    lireImagePage.mockReturnValueOnce(new Promise<Blob>((r) => (finPremiere = r))).mockResolvedValue(blob());
    ouvrir();
    const premier = lireImagePage.mock.calls[0][2] as AbortSignal;
    expect(premier.aborted).toBe(false);
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Source suivante" }));
    expect(premier.aborted).toBe(true);
    await tick();
    expect(creer).toHaveBeenCalledTimes(1);
    await act(async () => finPremiere(blob())); // réponse tardive de la première Source
    expect(creer).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("image-page").getAttribute("src")).toBe("blob:local-1");
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Source précédente" }));
    expect(revoquer).toHaveBeenCalledWith("blob:local-1");
    await tick();
    // Rechargée : jamais l'URL révoquée.
    expect(screen.getByTestId("image-page").getAttribute("src")).toBe("blob:local-2");
  });

  it("annule la requête et révoque à la fermeture et au démontage", async () => {
    lireImagePage.mockResolvedValue(blob());
    const { unmount } = ouvrir();
    const signal = lireImagePage.mock.calls[0][2] as AbortSignal;
    await tick();
    unmount();
    expect(signal.aborted).toBe(true);
    expect(revoquer).toHaveBeenCalledWith("blob:local-1");
  });

  it("aucun téléchargement, lien, nouvel onglet ni bouton d'enregistrement (normal et agrandi)", async () => {
    await ouvrirAgrandi();
    const verifier = () => {
      const d = dialogue();
      expect(d.querySelectorAll("a, [download], [target]")).toHaveLength(0);
      expect(within(d).queryByRole("link")).toBeNull();
      expect(within(d).queryByRole("button", { name: /télécharg|onglet|enregistr|ouvrir/i })).toBeNull();
      expect(d.querySelector("img")?.getAttribute("src")).toMatch(/^blob:/);
    };
    verifier();
    fireEvent.click(screen.getByTestId("retour-image"));
    verifier();
  });
});

describe("mode image agrandie", () => {
  it("« Agrandir » ou un tap sur l'image : l'image occupe le panneau, sans couche supplémentaire, focus sur « Retour »", async () => {
    await ouvrirAgrandi();
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Retour" }));
    for (const nom of ["Zoom avant", "Zoom arrière", "Réinitialiser", "Retour"]) {
      expect(within(dialogue()).getByRole("button", { name: nom })).toBeTruthy();
    }
    expect(screen.queryByTestId("extrait")).toBeNull();
    expect(niveau()).toBe(""); // jamais d'annonce à l'entrée dans le mode image
    expect(image().style.width).toBe("100%");
    fireEvent.click(screen.getByRole("button", { name: "Retour" }));
    expect(screen.getByTestId("extrait")).toBeTruthy();
    fireEvent.click(screen.getByTestId("cadre-image-page")); // tap sur l'image
    expect(screen.getByTestId("zone-image")).toBeTruthy();
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
  });

  it("boutons : paliers de 100 % à 400 %, bornes et annonce du niveau", async () => {
    await ouvrirAgrandi();
    const avant = () => screen.getByRole("button", { name: "Zoom avant" });
    const arriere = () => screen.getByRole("button", { name: "Zoom arrière" });
    const raz = () => screen.getByRole("button", { name: "Réinitialiser" });
    expect(arriere().getAttribute("aria-disabled")).toBe("true");
    expect(raz().getAttribute("aria-disabled")).toBe("true");
    const vus: string[] = [];
    for (let i = 0; i < 8; i++) {
      fireEvent.click(avant());
      vus.push(niveau() ?? "");
    }
    expect(vus).toEqual([
      "Zoom 125 %",
      "Zoom 150 %",
      "Zoom 200 %",
      "Zoom 250 %",
      "Zoom 300 %",
      "Zoom 400 %",
      "Zoom 400 %",
      "Zoom 400 %",
    ]);
    expect(image().style.width).toBe("400%");
    expect(avant().getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(arriere());
    expect(niveau()).toBe("Zoom 300 %");
    fireEvent.click(raz());
    expect(niveau()).toBe("Zoom 100 %");
    expect(image().style.width).toBe("100%");
    expect(screen.getByTestId("niveau-zoom").getAttribute("role")).toBe("status");
  });

  it("clavier : +, −, 0 et flèches (défilement)", async () => {
    await ouvrirAgrandi();
    const z = zone();
    z.focus();
    const defiler = vi.fn();
    z.scrollBy = defiler as unknown as typeof z.scrollBy;
    fireEvent.keyDown(z, { key: "+" });
    expect(niveau()).toBe("Zoom 125 %");
    fireEvent.keyDown(z, { key: "=" });
    expect(niveau()).toBe("Zoom 150 %");
    fireEvent.keyDown(z, { key: "-" });
    expect(niveau()).toBe("Zoom 125 %");
    fireEvent.keyDown(z, { key: "-" });
    fireEvent.keyDown(z, { key: "-" });
    expect(niveau()).toBe("Zoom 100 %");
    fireEvent.keyDown(z, { key: "+", ctrlKey: true }); // zoom du navigateur : non intercepté
    expect(niveau()).toBe("Zoom 100 %");
    fireEvent.keyDown(z, { key: "+" });
    fireEvent.keyDown(z, { key: "0" });
    expect(niveau()).toBe("Zoom 100 %");
    // Flèches : défilement, jamais Source précédente ou suivante.
    fireEvent.keyDown(z, { key: "ArrowRight" });
    fireEvent.keyDown(z, { key: "ArrowDown" });
    expect(defiler).toHaveBeenNthCalledWith(1, { left: 48, top: 0 });
    expect(defiler).toHaveBeenNthCalledWith(2, { left: 0, top: 48 });
    expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("Réseaux.pdf");
    expect(screen.getByTestId("zone-image")).toBeTruthy();
  });

  it("pincement à deux doigts et double tap", async () => {
    await ouvrirAgrandi();
    const z = zone();
    fireEvent.pointerDown(z, { pointerId: 1, clientX: 100, clientY: 100 });
    fireEvent.pointerDown(z, { pointerId: 2, clientX: 200, clientY: 100 });
    fireEvent.pointerMove(z, { pointerId: 2, clientX: 300, clientY: 100 }); // distance x2
    expect(niveau()).toBe("Zoom 200 %");
    fireEvent.pointerMove(z, { pointerId: 2, clientX: 1000, clientY: 100 }); // borné à 400 %
    expect(niveau()).toBe("Zoom 400 %");
    fireEvent.pointerMove(z, { pointerId: 2, clientX: 110, clientY: 100 }); // borné à 100 %
    expect(niveau()).toBe("Zoom 100 %");
    fireEvent.pointerUp(z, { pointerId: 2, clientX: 110, clientY: 100 });
    fireEvent.pointerUp(z, { pointerId: 1, clientX: 100, clientY: 100 });
    expect(niveau()).toBe("Zoom 100 %"); // un geste à deux doigts n'est pas un tap
    // Double tap : 100 % puis 200 %, puis retour à 100 %.
    for (const attendu of ["Zoom 200 %", "Zoom 100 %"]) {
      for (let i = 0; i < 2; i++) {
        fireEvent.pointerDown(z, { pointerId: 3, clientX: 50, clientY: 50 });
        fireEvent.pointerUp(z, { pointerId: 3, clientX: 50, clientY: 50 });
      }
      expect(niveau()).toBe(attendu);
    }
  });

  it("Échap en deux temps : d'abord le mode image (focus sur « Agrandir »), puis le panneau", async () => {
    await ouvrirAgrandi();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId("zone-image")).toBeNull();
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(document.activeElement).toBe(agrandir());
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("« Retour » rend le focus à « Agrandir » et garde l'image sans la recharger", async () => {
    await ouvrirAgrandi();
    fireEvent.click(screen.getByRole("button", { name: "Retour" }));
    expect(document.activeElement).toBe(agrandir());
    expect(screen.getByTestId("image-page").getAttribute("src")).toBe("blob:local-1");
    expect(lireImagePage).toHaveBeenCalledTimes(1);
    expect(revoquer).not.toHaveBeenCalled();
  });

  it("changer de source réinitialise le mode image et le zoom", async () => {
    await ouvrirAgrandi(false);
    fireEvent.click(screen.getByRole("button", { name: "Zoom avant" }));
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Source suivante" }));
    expect(screen.queryByTestId("zone-image")).toBeNull();
    await tick();
    expect(screen.getByRole("heading", { level: 2 }).textContent).toBe("Cours_TCP.pdf");
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Source précédente" }));
    await tick();
    expect(screen.queryByTestId("zone-image")).toBeNull();
    vi.useFakeTimers();
    fireEvent.click(agrandir());
    expect(niveau()).toBe("");
    expect(image().style.width).toBe("100%");
  });

  it("annonce du zoom : une seule annonce finale pour un pincement continu", async () => {
    await ouvrirAgrandi();
    const z = zone();
    const observateur = new MutationObserver(() => {});
    observateur.observe(screen.getByTestId("niveau-zoom"), { childList: true, characterData: true, subtree: true });
    fireEvent.pointerDown(z, { pointerId: 1, clientX: 100, clientY: 100 });
    fireEvent.pointerDown(z, { pointerId: 2, clientX: 200, clientY: 100 });
    for (let x = 210; x <= 400; x += 10) {
      fireEvent.pointerMove(z, { pointerId: 2, clientX: x, clientY: 100 });
      act(() => {
        vi.advanceTimersByTime(50);
      });
    }
    expect(annonce()).toBe("");
    expect(observateur.takeRecords()).toHaveLength(0);
    fireEvent.pointerUp(z, { pointerId: 2, clientX: 400, clientY: 100 });
    fireEvent.pointerUp(z, { pointerId: 1, clientX: 100, clientY: 100 });
    act(() => {
      vi.advanceTimersByTime(700);
    });
    expect(annonce()).toBe("Zoom 300 %");
    expect(observateur.takeRecords().length).toBeGreaterThan(0);
    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(observateur.takeRecords()).toHaveLength(0); // plus aucune annonce
    observateur.disconnect();
  });

  it("pincement : pointercancel, pointeur orphelin et troisième doigt", async () => {
    await ouvrirAgrandi();
    const z = zone();
    // pointercancel pendant un pincement : le doigt restant ne déclenche ni tap ni zoom.
    fireEvent.pointerDown(z, { pointerId: 1, clientX: 100, clientY: 100 });
    fireEvent.pointerDown(z, { pointerId: 2, clientX: 200, clientY: 100 });
    fireEvent.pointerCancel(z, { pointerId: 2 });
    fireEvent.pointerMove(z, { pointerId: 1, clientX: 150, clientY: 100 });
    expect(niveau()).toBe("");
    fireEvent.pointerUp(z, { pointerId: 1, clientX: 150, clientY: 100 });
    // Pointeur orphelin (capture perdue sans levée) purgé : un pincement neuf fonctionne.
    fireEvent.pointerDown(z, { pointerId: 5, clientX: 10, clientY: 10 });
    fireEvent.lostPointerCapture(z, { pointerId: 5 });
    fireEvent.pointerDown(z, { pointerId: 6, clientX: 100, clientY: 100 });
    fireEvent.pointerDown(z, { pointerId: 7, clientX: 200, clientY: 100 });
    fireEvent.pointerMove(z, { pointerId: 7, clientX: 300, clientY: 100 });
    expect(niveau()).toBe("Zoom 200 %");
    // Troisième doigt ignoré : le pincement en cours n'est pas perturbé.
    fireEvent.pointerDown(z, { pointerId: 8, clientX: 500, clientY: 500 });
    fireEvent.pointerMove(z, { pointerId: 8, clientX: 900, clientY: 900 });
    expect(niveau()).toBe("Zoom 200 %");
    fireEvent.pointerUp(z, { pointerId: 8, clientX: 900, clientY: 900 });
    fireEvent.pointerMove(z, { pointerId: 7, clientX: 400, clientY: 100 }); // ratio 3 : toujours suivi
    expect(niveau()).toBe("Zoom 300 %");
  });

  it("double tap : un glissement l'annule ; un appui sur la barre de défilement est ignoré", async () => {
    await ouvrirAgrandi();
    const z = zone();
    fireEvent.pointerDown(z, { pointerId: 1, clientX: 50, clientY: 50 });
    fireEvent.pointerUp(z, { pointerId: 1, clientX: 50, clientY: 50 });
    fireEvent.pointerDown(z, { pointerId: 2, clientX: 50, clientY: 50 });
    fireEvent.pointerMove(z, { pointerId: 2, clientX: 90, clientY: 50 }); // glissement : annule le premier tap
    fireEvent.pointerUp(z, { pointerId: 2, clientX: 90, clientY: 50 });
    fireEvent.pointerDown(z, { pointerId: 3, clientX: 90, clientY: 50 });
    fireEvent.pointerUp(z, { pointerId: 3, clientX: 90, clientY: 50 });
    expect(niveau()).toBe("");
    expect(image().style.width).toBe("100%");
    // Barre de défilement : la cible est la zone, hors du contenu (dimensions simulées).
    Object.defineProperty(z, "clientWidth", { configurable: true, value: 200 });
    Object.defineProperty(z, "clientHeight", { configurable: true, value: 200 });
    z.getBoundingClientRect = () =>
      ({ left: 0, top: 0, right: 215, bottom: 200, width: 215, height: 200, x: 0, y: 0, toJSON: () => ({}) }) as DOMRect;
    for (let i = 0; i < 2; i++) {
      fireEvent.pointerDown(z, { pointerId: 4, clientX: 208, clientY: 80 });
      fireEvent.pointerUp(z, { pointerId: 4, clientX: 208, clientY: 80 });
    }
    expect(image().style.width).toBe("100%");
  });

  it("zoom fractionnaire : tolérance aux bornes, calage en fin de geste, paliers depuis la valeur courante", async () => {
    await ouvrirAgrandi();
    const z = zone();
    const demarrer = (cible: number) => {
      fireEvent.pointerDown(z, { pointerId: 1, clientX: 0, clientY: 0 });
      fireEvent.pointerDown(z, { pointerId: 2, clientX: 100, clientY: 0 });
      fireEvent.pointerMove(z, { pointerId: 2, clientX: 100 * cible, clientY: 0 });
    };
    const finir = () => {
      fireEvent.pointerUp(z, { pointerId: 2 });
      fireEvent.pointerUp(z, { pointerId: 1 });
    };
    const raz = () => screen.getByRole("button", { name: "Réinitialiser" });
    demarrer(1.003); // 100,3 % : encore la borne (tolérance)
    expect(raz().getAttribute("aria-disabled")).toBe("true");
    expect(screen.getByRole("button", { name: "Zoom arrière" }).getAttribute("aria-disabled")).toBe("true");
    expect(parseFloat(image().style.width)).toBeCloseTo(100.3, 5);
    finir();
    expect(image().style.width).toBe("100%"); // calé
    demarrer(3.998);
    finir(); // 399,8 % : calé à 400 %
    expect(image().style.width).toBe("400%");
    expect(screen.getByRole("button", { name: "Zoom avant" }).getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(raz());
    demarrer(1.6);
    finir(); // 160 % : suivant 200, précédent 150
    expect(image().style.width).toBe("160%");
    fireEvent.click(screen.getByRole("button", { name: "Zoom avant" }));
    expect(niveau()).toBe("Zoom 200 %");
    fireEvent.click(raz());
    demarrer(1.6);
    finir();
    fireEvent.click(screen.getByRole("button", { name: "Zoom arrière" }));
    expect(image().style.width).toBe("150%");
  });
});

describe("erreur de chargement et nouvel essai", () => {
  it("« Réessayer » relance le chargement sans fermer le panneau", async () => {
    lireImagePage.mockRejectedValueOnce(new ErreurApi("SERVICE_INDISPONIBLE", 0)).mockResolvedValue(blob());
    ouvrir();
    await tick();
    expect(creer).not.toHaveBeenCalled();
    expect(revoquer).not.toHaveBeenCalled();
    const bouton = screen.getByRole("button", { name: "Réessayer" });
    expect(bouton.className).toContain("min-h-touch");
    fireEvent.click(bouton);
    expect(screen.getByTestId("squelette-image-page")).toBeTruthy();
    await tick();
    expect(lireImagePage).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId("image-page").getAttribute("src")).toBe("blob:local-1");
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(screen.queryByText("L'image de la page n'est pas disponible.")).toBeNull();
  });

  it("chaque URL d'objet est révoquée une seule fois entre deux sources", async () => {
    lireImagePage.mockResolvedValue(blob());
    ouvrir();
    await tick();
    fireEvent.click(within(dialogue()).getByRole("button", { name: "Source suivante" }));
    await tick();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(revoquer.mock.calls.map((c) => c[0]).sort()).toEqual(["blob:local-1", "blob:local-2"]);
  });

  it("StrictMode (double effet) : une seule URL reste active, les autres sont révoquées", async () => {
    lireImagePage.mockResolvedValue(blob());
    const vue = render(
      <StrictMode>
        <FournisseurPanneau sessionId={SESSION}>
          <ContextePanneau.Consumer>
            {(c) => (
              <button type="button" onClick={(e) => c?.ouvrir("cle", [S1, S2], 1, e.currentTarget)}>
                ouvrir
              </button>
            )}
          </ContextePanneau.Consumer>
          <PanneauExtrait />
        </FournisseurPanneau>
      </StrictMode>,
    );
    fireEvent.click(screen.getByRole("button", { name: "ouvrir" }));
    await tick();
    expect(creer.mock.calls.length - revoquer.mock.calls.length).toBe(1);
    const active = screen.getByTestId("image-page").getAttribute("src");
    expect(revoquer.mock.calls.map((c) => c[0])).not.toContain(active);
    vue.unmount();
    expect(creer.mock.calls.length - revoquer.mock.calls.length).toBe(0);
  });
});
