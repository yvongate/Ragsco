// Story 4.9 (frontend) : l'écran « Cette session n'existe plus. » est identique pour toute cause, aucune lecture du stockage du
// navigateur pour le contenu d'une session hors brouillons, brouillons supprimés à la déconnexion et à la suppression, et le
// stockage ne garde ni titre, ni message, ni résumé de session après la déconnexion.

import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi } from "@/lib/api/client";

const listerMessages = vi.fn();
const listerSessions = vi.fn();
vi.mock("@/lib/sessions/api", () => ({
  listerMessages: (...a: unknown[]) => listerMessages(...a),
  listerSessions: (...a: unknown[]) => listerSessions(...a),
}));
const signOut = vi.fn().mockResolvedValue({});
vi.mock("@/lib/auth/supabase", () => ({ clientSupabase: () => ({ auth: { signOut: (...a: unknown[]) => signOut(...a) } }) }));
const aller = vi.fn();
vi.mock("@/lib/auth/navigation", () => ({ aller: (...a: unknown[]) => aller(...a) }));

import { deconnecter } from "@/lib/auth/session";
import { enregistrerBrouillon, lireBrouillon } from "@/lib/brouillons";
import type { MessageSession } from "@/lib/sessions/api";
import { initialiserListe, lireEtatListe, reinitialiserListe } from "@/lib/sessions/liste";
import { appliquerSuppressionSession } from "@/lib/sessions/suppression";
import { VueSession } from "./vue-session";

const ID = (n: number) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const message = (n: number, role: "utilisateur" | "assistant", contenu: string): MessageSession =>
  ({ id: ID(n), role, contenu, statut: "ok", cree_le: new Date(Date.UTC(2026, 10, 13, 10, n)).toISOString(), sources: [] }) as unknown as MessageSession;

const TITRE = "Titre secret de session 4-9";
const QUESTION = "Question secrète 4-9";
const REPONSE = "Réponse secrète 4-9";

beforeEach(() => {
  listerMessages.mockReset();
  listerSessions.mockReset();
  signOut.mockClear();
  aller.mockClear();
  reinitialiserListe();
  window.scrollTo = vi.fn() as unknown as typeof window.scrollTo;
  window.localStorage.clear();
  window.sessionStorage.clear();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  window.localStorage.clear();
  window.sessionStorage.clear();
});

/** DOM rendu, sans les identifiants générés par React (`useId`) ni l'identifiant de session éventuel. */
const rendu = (c: HTMLElement) => c.innerHTML.replace(/_r_[a-z0-9]+_/g, "_id_").replace(/«r[a-z0-9]+»/g, "_id_");

describe("écran « Cette session n'existe plus. »", () => {
  it("identique pour une session d'autrui, supprimée, inconnue ou mal formée : même rendu, même lien, aucun titre ni message", async () => {
    const rendus: string[] = [];
    const causes: [string, string][] = [
      ["autrui", ID(1)],
      ["supprimée", ID(2)],
      ["inconnue", ID(3)],
      ["mal formée", "pas-un-uuid"],
    ];
    for (const [, id] of causes) {
      // Le serveur répond le MÊME `404 SESSION_INTROUVABLE` dans les trois premiers cas : le client ne peut pas les distinguer.
      listerMessages.mockRejectedValue(new ErreurApi("SESSION_INTROUVABLE", 404));
      const { container, unmount } = render(<VueSession sessionId={id} />);
      expect(await screen.findByText("Cette session n'existe plus.")).toBeTruthy();
      expect(screen.getByRole("link", { name: /Accueil/ }).getAttribute("href")).toBe("/accueil");
      expect(screen.queryAllByRole("article")).toHaveLength(0);
      expect(screen.queryByRole("textbox")).toBeNull();
      expect(container.textContent).not.toContain(TITRE);
      rendus.push(rendu(container).replaceAll(id, "ID"));
      unmount();
      cleanup();
    }
    expect(new Set(rendus).size).toBe(1);
  });
});

describe("stockage du navigateur", () => {
  it("la liste, les résultats et la conversation ne lisent que des brouillons dans le stockage", async () => {
    listerSessions.mockResolvedValue({
      items: [{ id: ID(1), titre: TITRE, cree_le: "2026-11-13T10:00:00Z", maj_le: "2026-11-13T10:00:00Z" }],
      next_cursor: null,
    });
    listerMessages.mockResolvedValue({ items: [message(1, "utilisateur", QUESTION), message(2, "assistant", REPONSE)], next_cursor: null });
    const lectures: string[] = [];
    const ecritures: [string, string][] = [];
    const getItem = Storage.prototype.getItem;
    const setItem = Storage.prototype.setItem;
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(function (this: Storage, cle: string) {
      lectures.push(cle);
      return getItem.call(this, cle);
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, cle: string, valeur: string) {
      ecritures.push([cle, valeur]);
      return setItem.call(this, cle, valeur);
    });
    initialiserListe("etudiant");
    await waitFor(() => expect(lireEtatListe().statut).toBe("ok"));
    render(<VueSession sessionId={ID(1)} />);
    await screen.findByText(REPONSE);
    expect(lectures.every((c) => c.startsWith("ragsco:brouillon:"))).toBe(true); // seuls les brouillons sont lus
    expect(ecritures.filter(([, v]) => v.includes(TITRE) || v.includes(QUESTION) || v.includes(REPONSE))).toEqual([]);
  });

  it("aucun module des sessions ne touche au stockage (analyse du code) ; seuls brouillons, retour, mode et message de connexion l'utilisent", () => {
    const racine = join(__dirname, "..", "..");
    const fichiers = (dossier: string): string[] =>
      readdirSync(dossier, { withFileTypes: true }).flatMap((e) =>
        e.isDirectory() ? fichiers(join(dossier, e.name)) : /\.(ts|tsx)$/.test(e.name) && !/\.test\./.test(e.name) ? [join(dossier, e.name)] : [],
      );
    const utilisateurs = fichiers(racine)
      .filter((f) => /localStorage|sessionStorage|indexedDB|document\.cookie/.test(readFileSync(f, "utf8")))
      .map((f) => f.slice(racine.length + 1).replaceAll("\\", "/"))
      .sort();
    expect(utilisateurs).toEqual([
      "lib/auth/message-connexion.ts",
      "lib/auth/retour.ts",
      "lib/auth/suppression-compte.ts", // story 8.1 : `localStorage.clear()` après la suppression du compte (aucune donnée de session lue)
      "lib/brouillons.ts",
      "lib/theme/mode.ts",
    ]);
  });

  it("brouillons supprimés à la déconnexion : le stockage ne contient ni titre, ni message, ni résumé de session", async () => {
    listerSessions.mockResolvedValue({
      items: [{ id: ID(1), titre: TITRE, cree_le: "2026-11-13T10:00:00Z", maj_le: "2026-11-13T10:00:00Z" }],
      next_cursor: null,
    });
    listerMessages.mockResolvedValue({ items: [message(1, "utilisateur", QUESTION), message(2, "assistant", REPONSE)], next_cursor: null });
    enregistrerBrouillon(ID(1), "brouillon de la session");
    enregistrerBrouillon(null, "brouillon de l'accueil");
    initialiserListe("etudiant");
    await waitFor(() => expect(lireEtatListe().statut).toBe("ok"));
    render(<VueSession sessionId={ID(1)} />);
    await screen.findByText(REPONSE);
    await deconnecter();
    const contenu = (s: Storage) => Array.from({ length: s.length }, (_, i) => `${s.key(i)}=${s.getItem(s.key(i) as string)}`).join("\n");
    for (const stockage of [window.localStorage, window.sessionStorage]) {
      const texte = contenu(stockage);
      expect(texte).not.toContain(TITRE);
      expect(texte).not.toContain(QUESTION);
      expect(texte).not.toContain(REPONSE);
      expect(texte).not.toContain("brouillon");
    }
    expect(lireBrouillon(ID(1))).toBeNull();
    expect(lireBrouillon(null)).toBeNull();
    expect(aller).toHaveBeenCalledWith("/");
  });

  it("brouillon de la session supprimé avec elle (try/catch si le stockage est bloqué)", () => {
    enregistrerBrouillon(ID(1), "à oublier");
    appliquerSuppressionSession(ID(1));
    expect(lireBrouillon(ID(1))).toBeNull();
    vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => {
      throw new Error("stockage bloqué");
    });
    expect(() => appliquerSuppressionSession(ID(2))).not.toThrow();
  });
});
