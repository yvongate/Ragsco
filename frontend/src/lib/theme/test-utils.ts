// Aides de test : simulation de `matchMedia` (mode sombre du système, largeur d'écran de 821 px).
import { vi } from "vitest";

type Ecouteur = (e: { matches: boolean }) => void;

export function simulerSysteme(sombreInitial: boolean, largeInitial = false) {
  let sombre = sombreInitial;
  let large = largeInitial;
  const parRequete = new Map<string, Set<Ecouteur>>();
  const ecouteursDe = (requete: string) => {
    if (!parRequete.has(requete)) parRequete.set(requete, new Set());
    return parRequete.get(requete)!;
  };
  const valeur = (requete: string) =>
    requete.includes("prefers-color-scheme: dark") ? sombre : requete.includes("min-width: 821px") ? large : false;
  const matchMedia = vi.fn((requete: string) => ({
    get matches() {
      return valeur(requete);
    },
    media: requete,
    addEventListener: (_: string, f: Ecouteur) => ecouteursDe(requete).add(f),
    removeEventListener: (_: string, f: Ecouteur) => ecouteursDe(requete).delete(f),
  }));
  vi.stubGlobal("matchMedia", matchMedia);
  Object.defineProperty(window, "matchMedia", { configurable: true, writable: true, value: matchMedia });
  const declencher = (requete: string, v: boolean) => ecouteursDe(requete).forEach((f) => f({ matches: v }));
  return {
    basculer(v: boolean) {
      sombre = v;
      declencher("(prefers-color-scheme: dark)", v);
    },
    /** Passe à 821 px et plus (true) ou à 820 px et moins (false). */
    elargir(v: boolean) {
      large = v;
      declencher("(min-width: 821px)", v);
    },
    ecouteurs: ecouteursDe("(prefers-color-scheme: dark)"),
  };
}
