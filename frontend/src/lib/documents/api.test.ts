import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ErreurApi } from "@/lib/api/client";

const jetonCourant = vi.fn();
const refreshSession = vi.fn();
const signalerConnexionExpiree = vi.fn();
const appelerApi = vi.fn();

vi.mock("@/lib/auth/supabase", () => ({
  jetonCourant: () => jetonCourant(),
  clientSupabase: () => ({ auth: { refreshSession } }),
}));
vi.mock("@/lib/auth/session", () => ({
  appelerApi: (...args: unknown[]) => appelerApi(...args),
  signalerConnexionExpiree: () => signalerConnexionExpiree(),
}));

import {
  ErreurImport,
  autoriserPassage,
  envoyerDocument,
  listerDocuments,
  listerMatieres,
  listerPassagesQuarantaine,
  modifierDocument,
  obtenirDocument,
  relancerIndexation,
  renommerMatiere,
  retirerPassage,
} from "./api";

class XhrFactice {
  static instances: XhrFactice[] = [];
  static reponses: { status: number; corps: unknown }[] = [];
  method = "";
  url = "";
  headers: Record<string, string> = {};
  withCredentials = false;
  timeout = 0;
  status = 0;
  responseText = "";
  corps: FormData | null = null;
  upload: { onprogress: ((e: ProgressEvent) => void) | null } = { onprogress: null };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  ontimeout: (() => void) | null = null;
  onabort: (() => void) | null = null;
  constructor() {
    XhrFactice.instances.push(this);
  }
  open(m: string, u: string) {
    this.method = m;
    this.url = u;
  }
  setRequestHeader(k: string, v: string) {
    this.headers[k] = v;
  }
  send(corps: FormData) {
    this.corps = corps;
    queueMicrotask(() => {
      this.upload.onprogress?.({ lengthComputable: true, loaded: 50, total: 100 } as ProgressEvent);
      const r = XhrFactice.reponses.shift();
      if (!r) return;
      this.status = r.status;
      this.responseText = typeof r.corps === "string" ? r.corps : JSON.stringify(r.corps);
      this.onload?.();
    });
  }
  abort() {
    this.onabort?.();
  }
}

const DONNEES = {
  fichier: new File(["%PDF-"], "cours.pdf", { type: "application/pdf" }),
  nom: "Cours",
  matiere: "Réseaux",
  categorie: "cours",
  description: "",
};
const DOC = { id: "d1", nom: "Cours" };

beforeEach(() => {
  XhrFactice.instances = [];
  XhrFactice.reponses = [];
  vi.stubGlobal("XMLHttpRequest", XhrFactice);
  jetonCourant.mockResolvedValue("jeton-1");
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe("liste et matières", () => {
  it("transmet tri, sens, recherche et curseur opaque tel quel", async () => {
    appelerApi.mockResolvedValue({ items: [], next_cursor: null });
    await listerDocuments({ tri: "nom", sens: "asc", q: " réseaux ", cursor: "a+b/c==" });
    const url = appelerApi.mock.calls[0][0] as string;
    const params = new URL(url, "http://x").searchParams;
    expect(url.startsWith("/api/v1/admin/documents?")).toBe(true);
    expect(params.get("tri")).toBe("nom");
    expect(params.get("sens")).toBe("asc");
    expect(params.get("q")).toBe("réseaux");
    expect(params.get("cursor")).toBe("a+b/c==");
  });

  it("n'envoie ni q vide ni curseur absent", async () => {
    appelerApi.mockResolvedValue({ items: [], next_cursor: null });
    await listerDocuments({ tri: "importe_le", sens: "desc", q: "  " });
    const params = new URL(appelerApi.mock.calls[0][0] as string, "http://x").searchParams;
    expect(params.has("q")).toBe(false);
    expect(params.has("cursor")).toBe(false);
  });

  it("transmet sansRejeu à l'appel d'API", async () => {
    appelerApi.mockResolvedValue({ items: [], next_cursor: null });
    await listerDocuments({ tri: "nom", sens: "asc", q: "", sansRejeu: true });
    expect(appelerApi.mock.calls[0][1]).toMatchObject({ sansRejeu: true });
  });

  it("relancerIndexation : POST sur la route d'indexation, identifiant encodé", async () => {
    appelerApi.mockResolvedValue({});
    await relancerIndexation("a b");
    expect(appelerApi.mock.calls[0][0]).toBe("/api/v1/admin/documents/a%20b/indexation");
    expect(appelerApi.mock.calls[0][1]).toMatchObject({ method: "POST" });
  });

  it("lit les matières", async () => {
    appelerApi.mockResolvedValue([]);
    await listerMatieres();
    expect(appelerApi.mock.calls[0][0]).toBe("/api/v1/admin/matieres");
  });
});

describe("détail, modification et passages en quarantaine (story 2.7)", () => {
  const ID = "00000000-0000-4000-8000-000000000001";
  const appel = () => ({ chemin: appelerApi.mock.calls[0][0], options: appelerApi.mock.calls[0][1] });

  it("obtenirDocument : GET du détail, sans rejeu pour une actualisation de fond", async () => {
    appelerApi.mockResolvedValue({});
    await obtenirDocument(ID, { sansRejeu: true });
    expect(appel().chemin).toBe(`/api/v1/admin/documents/${ID}`);
    expect(appel().options).toMatchObject({ sansRejeu: true });
    expect(appel().options.method).toBeUndefined();
  });

  it("modifierDocument : PATCH avec la matière donnée par son nom", async () => {
    appelerApi.mockResolvedValue({});
    await modifierDocument(ID, { nom: "N", matiere: "Algèbre" });
    expect(appel().chemin).toBe(`/api/v1/admin/documents/${ID}`);
    expect(appel().options).toMatchObject({ method: "PATCH", body: { nom: "N", matiere: "Algèbre" } });
  });

  it("renommerMatiere : PATCH de la matière avec le nouveau nom, identifiant encodé", async () => {
    appelerApi.mockResolvedValue({});
    await renommerMatiere("a b", "Nouveau");
    expect(appel().chemin).toBe("/api/v1/admin/matieres/a%20b");
    expect(appel().options).toMatchObject({ method: "PATCH", body: { nom: "Nouveau" } });
  });

  it("passages : liste, autorisation (POST) et retrait (DELETE)", async () => {
    appelerApi.mockResolvedValue({});
    await listerPassagesQuarantaine(ID);
    expect(appel().chemin).toBe(`/api/v1/admin/documents/${ID}/passages-en-quarantaine`);
    appelerApi.mockClear();
    await autoriserPassage(ID, "p/1");
    expect(appel().chemin).toBe(`/api/v1/admin/documents/${ID}/passages/p%2F1/autoriser`);
    expect(appel().options).toMatchObject({ method: "POST" });
    appelerApi.mockClear();
    await retirerPassage(ID, "p1");
    expect(appel().chemin).toBe(`/api/v1/admin/documents/${ID}/passages/p1`);
    expect(appel().options).toMatchObject({ method: "DELETE" });
  });
});

describe("envoyerDocument", () => {
  it("envoie en multipart avec le jeton, sans cookie, et rapporte la progression", async () => {
    XhrFactice.reponses.push({ status: 201, corps: DOC });
    const progression = vi.fn();
    const document = await envoyerDocument(DONNEES, { surProgression: progression });
    const xhr = XhrFactice.instances[0];
    expect(document).toEqual(DOC);
    expect(xhr.method).toBe("POST");
    expect(xhr.url).toBe("http://api.test/api/v1/admin/documents");
    expect(xhr.headers.Authorization).toBe("Bearer jeton-1");
    expect(xhr.withCredentials).toBe(false);
    expect(xhr.corps?.get("nom")).toBe("Cours");
    expect(xhr.corps?.get("matiere")).toBe("Réseaux");
    expect(xhr.corps?.get("categorie")).toBe("cours");
    expect(xhr.corps?.has("description")).toBe(false);
    expect(progression).toHaveBeenCalledWith(50);
    expect(progression).toHaveBeenLastCalledWith(100);
  });

  it("n'écrit ni jeton ni nom de fichier dans la console", async () => {
    const espions = (["log", "info", "warn", "error", "debug"] as const).map((m) =>
      vi.spyOn(console, m).mockImplementation(() => {}),
    );
    XhrFactice.reponses.push({ status: 201, corps: DOC });
    await envoyerDocument(DONNEES);
    espions.forEach((e) => expect(e).not.toHaveBeenCalled());
  });

  it("409 DOUBLON : porte l'identifiant du document existant", async () => {
    XhrFactice.reponses.push({ status: 409, corps: { code: "DOUBLON", details: { document_id: "abc" } } });
    const e = await envoyerDocument(DONNEES).catch((x: unknown) => x);
    expect(e).toBeInstanceOf(ErreurImport);
    expect((e as ErreurImport).code).toBe("DOUBLON");
    expect((e as ErreurImport).documentId).toBe("abc");
  });

  it("déduit le code du statut quand le corps est illisible", async () => {
    XhrFactice.reponses.push({ status: 413, corps: "pas du json" });
    expect(((await envoyerDocument(DONNEES).catch((x: unknown) => x)) as ErreurApi).code).toBe(
      "FICHIER_TROP_VOLUMINEUX",
    );
    XhrFactice.reponses.push({ status: 503, corps: "" });
    expect(((await envoyerDocument(DONNEES).catch((x: unknown) => x)) as ErreurApi).code).toBe(
      "SERVICE_INDISPONIBLE",
    );
  });

  it("401 CONNEXION_EXPIREE : renouvelle le jeton une fois puis rejoue", async () => {
    XhrFactice.reponses.push({ status: 401, corps: { code: "CONNEXION_EXPIREE" } });
    XhrFactice.reponses.push({ status: 201, corps: DOC });
    refreshSession.mockResolvedValue({ data: { session: { access_token: "jeton-2" } }, error: null });
    await expect(envoyerDocument(DONNEES)).resolves.toEqual(DOC);
    expect(refreshSession).toHaveBeenCalledTimes(1);
    expect(XhrFactice.instances[1].headers.Authorization).toBe("Bearer jeton-2");
    expect(signalerConnexionExpiree).not.toHaveBeenCalled();
  });

  it("401 persistant : un seul renouvellement puis écran de connexion expirée", async () => {
    XhrFactice.reponses.push({ status: 401, corps: { code: "CONNEXION_EXPIREE" } });
    XhrFactice.reponses.push({ status: 401, corps: { code: "CONNEXION_EXPIREE" } });
    refreshSession.mockResolvedValue({ data: { session: { access_token: "jeton-2" } }, error: null });
    await expect(envoyerDocument(DONNEES)).rejects.toMatchObject({ code: "CONNEXION_EXPIREE" });
    expect(refreshSession).toHaveBeenCalledTimes(1);
    expect(XhrFactice.instances).toHaveLength(2);
    expect(signalerConnexionExpiree).toHaveBeenCalledTimes(1);
  });

  it("renouvellement impossible : écran de connexion expirée sans rejeu", async () => {
    XhrFactice.reponses.push({ status: 401, corps: { code: "CONNEXION_EXPIREE" } });
    refreshSession.mockResolvedValue({ data: { session: null }, error: new Error("x") });
    await expect(envoyerDocument(DONNEES)).rejects.toBeInstanceOf(ErreurApi);
    expect(XhrFactice.instances).toHaveLength(1);
    expect(signalerConnexionExpiree).toHaveBeenCalledTimes(1);
  });

  it("annulation : abort() de la requête", async () => {
    const c = new AbortController();
    XhrFactice.reponses = [];
    const p = envoyerDocument(DONNEES, { signal: c.signal }).catch((x: unknown) => x);
    await Promise.resolve();
    await Promise.resolve();
    c.abort();
    const e = await p;
    expect((e as Error).name).toBe("AbortError");
  });

  it("erreur réseau : SERVICE_INDISPONIBLE", async () => {
    vi.stubGlobal(
      "XMLHttpRequest",
      class extends XhrFactice {
        send() {
          queueMicrotask(() => this.onerror?.());
        }
      },
    );
    await expect(envoyerDocument(DONNEES)).rejects.toMatchObject({ code: "SERVICE_INDISPONIBLE" });
  });
});

describe("envoyerDocument : robustesse", () => {
  it("pose un délai de 10 minutes", async () => {
    XhrFactice.reponses.push({ status: 201, corps: DOC });
    await envoyerDocument(DONNEES);
    expect(XhrFactice.instances[0].timeout).toBe(600_000);
  });

  it("délai dépassé : SERVICE_INDISPONIBLE", async () => {
    vi.stubGlobal(
      "XMLHttpRequest",
      class extends XhrFactice {
        send() {
          queueMicrotask(() => this.ontimeout?.());
        }
      },
    );
    await expect(envoyerDocument(DONNEES)).rejects.toMatchObject({ code: "SERVICE_INDISPONIBLE" });
  });

  it.each([["null"], ["{}"], ['{"id":3}'], ['"texte"'], ["pas du json"]])(
    "2xx au corps invalide (%s) : REPONSE_INVALIDE",
    async (corps) => {
      XhrFactice.reponses.push({ status: 201, corps });
      await expect(envoyerDocument(DONNEES)).rejects.toMatchObject({ code: "REPONSE_INVALIDE" });
    },
  );

  it.each([
    [422, "FICHIER_REFUSE"],
    [413, "FICHIER_TROP_VOLUMINEUX"],
    [415, "FORMAT_NON_PRIS_EN_CHARGE"],
    [409, "DOUBLON"],
    [500, "SERVICE_INDISPONIBLE"],
    [502, "SERVICE_INDISPONIBLE"],
    [503, "SERVICE_INDISPONIBLE"],
    [400, "ERREUR_INCONNUE"],
    [403, "ERREUR_INCONNUE"],
  ])("statut %i au corps illisible : %s", async (statut, code) => {
    XhrFactice.reponses.push({ status: statut, corps: "<html>" });
    await expect(envoyerDocument(DONNEES)).rejects.toMatchObject({ code });
  });

  it.each([
    ["docx", "docx"],
    ["pptx", "pptx"],
    [undefined, undefined],
  ])("415 : details.format_detecte %s est conservé (%s)", async (detecte, attendu) => {
    XhrFactice.reponses.push({
      status: 415,
      corps: { code: "FORMAT_NON_PRIS_EN_CHARGE", ...(detecte ? { details: { format_detecte: detecte } } : {}) },
    });
    await expect(envoyerDocument(DONNEES)).rejects.toMatchObject({
      code: "FORMAT_NON_PRIS_EN_CHARGE",
      status: 415,
      formatDetecte: attendu,
    });
  });

  it("401 au corps illisible : traité comme CONNEXION_EXPIREE (renouvellement)", async () => {
    XhrFactice.reponses.push({ status: 401, corps: "<html>" });
    XhrFactice.reponses.push({ status: 201, corps: DOC });
    refreshSession.mockResolvedValue({ data: { session: { access_token: "j2" } }, error: null });
    await expect(envoyerDocument(DONNEES)).resolves.toEqual(DOC);
    expect(refreshSession).toHaveBeenCalledTimes(1);
  });
});
