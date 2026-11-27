import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi } from "@/lib/api/client";

const signOut = vi.fn();
const refreshSession = vi.fn();
const requete = vi.fn();
const aller = vi.fn();

vi.mock("./supabase", () => ({
  clientSupabase: () => ({ auth: { signOut, refreshSession } }),
}));
vi.mock("./navigation", () => ({ aller: (u: string) => aller(u) }));
vi.mock("@/lib/api/client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api/client")>()),
  requete: (...args: unknown[]) => requete(...args),
}));

import { enregistrerBrouillon, lireBrouillon } from "@/lib/brouillons";
import { lireRetour, memoriserRetour } from "./retour";
import { appelerApi, changerDeCompte, deconnecter, lireProfilEnCache, memoriserProfil } from "./session";

const EXPIRE = () => new ErreurApi("CONNEXION_EXPIREE", 401);

beforeEach(() => {
  signOut.mockResolvedValue({ error: null });
  window.history.pushState({}, "", "/sessions/7?x=1");
});
afterEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
  vi.clearAllMocks();
});

describe("deconnecter", () => {
  it("révoque localement, purge profil et brouillons, retourne à /", async () => {
    memoriserProfil({ id: "u", email: "a@example.invalid", nom: null, actif: true, role: "etudiant", mode_affichage: "systeme", information_vue: true });
    enregistrerBrouillon("s1", "texte");
    await deconnecter();
    expect(signOut).toHaveBeenCalledWith({ scope: "local" });
    expect(lireProfilEnCache()).toBeNull();
    expect(lireBrouillon("s1")).toBeNull();
    expect(aller).toHaveBeenCalledWith("/");
  });

  it("efface le retour mémorisé", async () => {
    memoriserRetour("/sessions/3");
    await deconnecter();
    expect(lireRetour()).toBeNull();
  });

  it("changerDeCompte purge brouillons et retour, puis retourne à /", async () => {
    enregistrerBrouillon("s1", "x");
    memoriserRetour("/sessions/3");
    await changerDeCompte();
    expect(signOut).toHaveBeenCalledWith({ scope: "local" });
    expect(lireBrouillon("s1")).toBeNull();
    expect(lireRetour()).toBeNull();
    expect(aller).toHaveBeenCalledWith("/");
  });

  it("purge et retourne à / même si signOut échoue", async () => {
    signOut.mockRejectedValue(new Error("réseau"));
    enregistrerBrouillon(null, "x");
    await deconnecter();
    expect(lireBrouillon()).toBeNull();
    expect(aller).toHaveBeenCalledWith("/");
  });
});

describe("appelerApi", () => {
  it("retourne la réponse sans renouvellement", async () => {
    requete.mockResolvedValue({ ok: true });
    await expect(appelerApi("/api/v1/me")).resolves.toEqual({ ok: true });
    expect(refreshSession).not.toHaveBeenCalled();
  });

  it("renouvelle le jeton une fois puis rejoue", async () => {
    requete.mockRejectedValueOnce(EXPIRE()).mockResolvedValueOnce({ ok: 1 });
    refreshSession.mockResolvedValue({ data: { session: { access_token: "t" } }, error: null });
    await expect(appelerApi("/api/v1/me")).resolves.toEqual({ ok: 1 });
    expect(refreshSession).toHaveBeenCalledTimes(1);
    expect(requete).toHaveBeenCalledTimes(2);
    expect(aller).not.toHaveBeenCalled();
  });

  it("renouvellement raté : session purgée, brouillon conservé, écran d'expiration, retour posé", async () => {
    requete.mockRejectedValue(EXPIRE());
    refreshSession.mockResolvedValue({ data: { session: null }, error: new Error("refus") });
    enregistrerBrouillon("s1", "mon brouillon");
    await expect(appelerApi("/api/v1/me")).rejects.toBeInstanceOf(ErreurApi);
    expect(signOut).toHaveBeenCalledWith({ scope: "local" });
    expect(lireBrouillon("s1")).toBe("mon brouillon");
    expect(lireRetour()).toBe("/sessions/7?x=1");
    expect(aller).toHaveBeenCalledWith("/connexion-expiree");
  });

  it("rejeu encore expiré : écran d'expiration, un seul renouvellement", async () => {
    requete.mockRejectedValue(EXPIRE());
    refreshSession.mockResolvedValue({ data: { session: { access_token: "t" } }, error: null });
    await expect(appelerApi("/api/v1/me")).rejects.toBeInstanceOf(ErreurApi);
    expect(refreshSession).toHaveBeenCalledTimes(1);
    expect(aller).toHaveBeenCalledWith("/connexion-expiree");
  });

  it("ne traite pas les autres erreurs comme une expiration", async () => {
    requete.mockRejectedValue(new ErreurApi("ACCES_REFUSE", 403));
    await expect(appelerApi("/api/v1/admin/acces")).rejects.toMatchObject({ code: "ACCES_REFUSE" });
    expect(refreshSession).not.toHaveBeenCalled();
    expect(aller).not.toHaveBeenCalled();
  });
});
