import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi } from "@/lib/api/client";

const exchangeCodeForSession = vi.fn();
const signOut = vi.fn();
const requete = vi.fn();

vi.mock("./supabase", () => ({
  clientSupabase: () => ({ auth: { exchangeCodeForSession, signOut } }),
}));
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  requete: (...args: unknown[]) => requete(...args),
}));

import { traiterRetourGithub } from "./callback";
import { memoriserRetour } from "./retour";
import { lireProfilEnCache, purgerProfil } from "./session";

const PROFIL = { id: "u1", email: "a@example.invalid", nom: null, actif: true, role: "etudiant" as const };

beforeEach(() => {
  exchangeCodeForSession.mockResolvedValue({ error: null });
  signOut.mockResolvedValue({ error: null });
});
afterEach(() => {
  window.sessionStorage.clear();
  purgerProfil();
  vi.clearAllMocks();
});

describe("traiterRetourGithub", () => {
  it("première connexion : POST /api/v1/me puis /accueil", async () => {
    requete.mockResolvedValue(PROFIL);
    const r = await traiterRetourGithub(new URLSearchParams("code=abc"));
    expect(exchangeCodeForSession).toHaveBeenCalledWith("abc");
    expect(requete).toHaveBeenCalledWith("/api/v1/me", { method: "POST" });
    expect(r).toEqual({ type: "connecte", destination: "/accueil" });
    expect(lireProfilEnCache()).toEqual(PROFIL);
  });

  it("administrateur : /admin", async () => {
    requete.mockResolvedValue({ ...PROFIL, role: "administrateur" });
    expect(await traiterRetourGithub(new URLSearchParams("code=abc"))).toEqual({
      type: "connecte",
      destination: "/admin",
    });
  });

  it("reconnexion : retour valide prioritaire, retour externe ignoré", async () => {
    requete.mockResolvedValue(PROFIL);
    memoriserRetour("/sessions/3");
    expect(await traiterRetourGithub(new URLSearchParams("code=abc"))).toEqual({
      type: "connecte",
      destination: "/sessions/3",
    });
    window.sessionStorage.setItem("ragsco:retour", "https://x.fr");
    expect(await traiterRetourGithub(new URLSearchParams("code=abc"))).toEqual({
      type: "connecte",
      destination: "/accueil",
    });
  });

  it("retour GitHub en erreur ou sans code : échec, sans appel", async () => {
    expect(await traiterRetourGithub(new URLSearchParams("error=access_denied"))).toEqual({
      type: "retour-connexion",
      message: "echec",
    });
    expect(await traiterRetourGithub(new URLSearchParams(""))).toEqual({
      type: "retour-connexion",
      message: "echec",
    });
    expect(exchangeCodeForSession).not.toHaveBeenCalled();
    expect(requete).not.toHaveBeenCalled();
  });

  it("code invalide : échec", async () => {
    exchangeCodeForSession.mockResolvedValue({ error: new Error("invalide") });
    expect((await traiterRetourGithub(new URLSearchParams("code=x"))).type).toBe("retour-connexion");
    expect(requete).not.toHaveBeenCalled();
  });

  it("EMAIL_ABSENT : session locale purgée, message dédié", async () => {
    requete.mockRejectedValue(new ErreurApi("EMAIL_ABSENT", 403));
    expect(await traiterRetourGithub(new URLSearchParams("code=abc"))).toEqual({
      type: "retour-connexion",
      message: "EMAIL_ABSENT",
    });
    expect(signOut).toHaveBeenCalledWith({ scope: "local" });
  });

  it("RATE_LIMITED : message d'attente de connexion", async () => {
    requete.mockRejectedValue(new ErreurApi("RATE_LIMITED", 429, 30));
    expect(await traiterRetourGithub(new URLSearchParams("code=abc"))).toEqual({
      type: "retour-connexion",
      message: "RATE_LIMITED",
    });
  });

  it("COMPTE_DESACTIVE : écran dédié", async () => {
    requete.mockRejectedValue(new ErreurApi("COMPTE_DESACTIVE", 403));
    expect(await traiterRetourGithub(new URLSearchParams("code=abc"))).toEqual({ type: "desactive" });
  });

  it("autre erreur : échec générique et session purgée", async () => {
    requete.mockRejectedValue(new ErreurApi("CONNEXION_EXPIREE", 401));
    expect(await traiterRetourGithub(new URLSearchParams("code=abc"))).toEqual({
      type: "retour-connexion",
      message: "echec",
    });
    expect(signOut).toHaveBeenCalled();
  });
});
