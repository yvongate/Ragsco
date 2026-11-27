import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  CLE_CACHE_MODE,
  SCRIPT_PRE_HYDRATATION,
  appliquerMode,
  definirModeLocal,
  demarrerSuiviSysteme,
  lireMode,
  lireModeCache,
  memoriserModeCache,
  reinitialiserMode,
} from "./mode";
import { simulerSysteme } from "./test-utils";

const sombre = () => document.documentElement.classList.contains("dark");

beforeEach(() => {
  document.documentElement.classList.remove("dark");
});
afterEach(() => {
  reinitialiserMode();
  window.localStorage.clear();
  vi.unstubAllGlobals();
});

describe("application du mode", () => {
  it("clair et sombre ne dépendent pas du système", () => {
    simulerSysteme(true);
    appliquerMode("clair");
    expect(sombre()).toBe(false);
    simulerSysteme(false);
    appliquerMode("sombre");
    expect(sombre()).toBe(true);
  });

  it("système suit prefers-color-scheme", () => {
    simulerSysteme(true);
    appliquerMode("systeme");
    expect(sombre()).toBe(true);
    simulerSysteme(false);
    appliquerMode("systeme");
    expect(sombre()).toBe(false);
  });

  it("système : le changement du système est suivi en direct, pas en mode clair", () => {
    const systeme = simulerSysteme(false);
    definirModeLocal("systeme");
    const arreter = demarrerSuiviSysteme();
    expect(sombre()).toBe(false);
    systeme.basculer(true);
    expect(sombre()).toBe(true);
    systeme.basculer(false);
    expect(sombre()).toBe(false);
    definirModeLocal("clair");
    systeme.basculer(true);
    expect(sombre()).toBe(false);
    arreter();
    expect(systeme.ecouteurs.size).toBe(0);
  });
});

describe("suivi du système", () => {
  it("démarré deux fois : un seul écouteur matchMedia", () => {
    const systeme = simulerSysteme(false);
    const arreter1 = demarrerSuiviSysteme();
    const arreter2 = demarrerSuiviSysteme();
    expect(systeme.ecouteurs.size).toBe(1);
    arreter1();
    arreter2();
    expect(systeme.ecouteurs.size).toBe(0);
  });
});

describe("cache local", () => {
  it("mémorise sous une clé dédiée et relit", () => {
    memoriserModeCache("sombre");
    expect(window.localStorage.getItem(CLE_CACHE_MODE)).toBe("sombre");
    expect(lireModeCache()).toBe("sombre");
  });

  it("ignore une valeur inconnue", () => {
    window.localStorage.setItem(CLE_CACHE_MODE, "violet");
    expect(lireModeCache()).toBeNull();
    expect(lireMode()).toBe("systeme");
  });

  it("stockage indisponible : aucune exception", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("bloqué");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("bloqué");
    });
    expect(lireModeCache()).toBeNull();
    expect(() => memoriserModeCache("clair")).not.toThrow();
    simulerSysteme(false);
    expect(() => definirModeLocal("sombre")).not.toThrow();
    expect(sombre()).toBe(true);
  });

  it("definirModeLocal applique, met en cache et prévient les abonnés", () => {
    simulerSysteme(false);
    definirModeLocal("sombre");
    expect(sombre()).toBe(true);
    expect(lireModeCache()).toBe("sombre");
    expect(lireMode()).toBe("sombre");
  });
});

describe("script de pré-hydratation", () => {
  const executer = () => new Function(SCRIPT_PRE_HYDRATATION)();

  it("cache sombre : classe dark posée même si le système est clair", () => {
    simulerSysteme(false);
    window.localStorage.setItem(CLE_CACHE_MODE, "sombre");
    executer();
    expect(sombre()).toBe(true);
  });

  it("cache clair : pas de classe dark même si le système est sombre", () => {
    simulerSysteme(true);
    window.localStorage.setItem(CLE_CACHE_MODE, "clair");
    document.documentElement.classList.add("dark");
    executer();
    expect(sombre()).toBe(false);
  });

  it("sans cache ou en système : suit le système", () => {
    simulerSysteme(true);
    executer();
    expect(sombre()).toBe(true);
    window.localStorage.setItem(CLE_CACHE_MODE, "systeme");
    simulerSysteme(false);
    executer();
    expect(sombre()).toBe(false);
  });

  it("stockage bloqué : retombe sur le système sans lever d'exception", () => {
    simulerSysteme(true);
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("bloqué");
    });
    expect(executer).not.toThrow();
    expect(sombre()).toBe(true);
  });

  it("utilise la même clé que le cache", () => {
    expect(SCRIPT_PRE_HYDRATATION).toContain(JSON.stringify(CLE_CACHE_MODE));
  });
});
