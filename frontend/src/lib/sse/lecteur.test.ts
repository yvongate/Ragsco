import { describe, expect, it } from "vitest";
import type { EvenementFlux } from "./evenements";
import { lireEvenements } from "./lecteur";

const enc = new TextEncoder();

function flux(morceaux: Uint8Array[]): ReadableStream<Uint8Array> {
  let i = 0;
  return new ReadableStream<Uint8Array>({
    pull(c) {
      if (i < morceaux.length) c.enqueue(morceaux[i++]);
      else c.close();
    },
  });
}

async function lire(f: ReadableStream<Uint8Array>, signal?: AbortSignal): Promise<EvenementFlux[]> {
  const sortie: EvenementFlux[] = [];
  for await (const e of lireEvenements(f, signal)) sortie.push(e);
  return sortie;
}

const trame = (nom: string, donnees: unknown) => `event: ${nom}\ndata: ${JSON.stringify(donnees)}\n\n`;
const ID = "00000000-0000-4000-8000-000000000001";

const SEQUENCE =
  trame("etape", { etape: "recherche", nb_documents: 3 }) +
  trame("etape", { etape: "generation", decision: "cours" }) +
  trame("jeton", { texte: "Bonjour é " }) +
  trame("jeton", { texte: "monde 😀" }) +
  trame("fin", { message_id: ID, statut: "ok", decision: "cours", issue: "ok", web_non_consulte: false, sujet_sensible: false });

describe("lecteur de flux SSE", () => {
  it("lit les événements typés dans l'ordre", async () => {
    const r = await lire(flux([enc.encode(SEQUENCE)]));
    expect(r.map((e) => e.nom)).toEqual(["etape", "etape", "jeton", "jeton", "fin"]);
    expect(r[0]).toMatchObject({ nom: "etape", etape: "recherche", nbDocuments: 3, decision: null });
    expect(r[2]).toEqual({ nom: "jeton", texte: "Bonjour é " });
    expect(r[4]).toMatchObject({ nom: "fin", messageId: ID, issue: "ok", decision: "cours", sujetSensible: false });
  });

  it("reconstitue les trames coupées à n'importe quel octet (UTF-8 multi-octets compris)", async () => {
    const octets = enc.encode(SEQUENCE);
    const attendu = await lire(flux([octets]));
    expect(attendu).toHaveLength(5);
    for (let coupe = 1; coupe < octets.length; coupe++) {
      const r = await lire(flux([octets.slice(0, coupe), octets.slice(coupe)]));
      expect(r).toEqual(attendu);
    }
  });

  it("lit un flux livré octet par octet", async () => {
    const octets = enc.encode(SEQUENCE);
    const r = await lire(flux(Array.from(octets, (o) => new Uint8Array([o]))));
    expect(r.map((e) => e.nom)).toEqual(["etape", "etape", "jeton", "jeton", "fin"]);
    expect(r[3]).toEqual({ nom: "jeton", texte: "monde 😀" });
  });

  it("recompose un caractère multi-octets coupé entre deux fragments", async () => {
    const octets = enc.encode(trame("jeton", { texte: "€😀" }));
    const i = octets.indexOf(0xf0) + 2; // au milieu des 4 octets de l'emoji
    const r = await lire(flux([octets.slice(0, i), octets.slice(i)]));
    expect(r).toEqual([{ nom: "jeton", texte: "€😀" }]);
  });

  it("ignore les lignes de commentaire (maintien de connexion), y compris au milieu d'une trame", async () => {
    const t =
      ": keep-alive\n\n" +
      "event: jeton\n: commentaire\ndata: {\"texte\":\"a\"}\n\n" +
      ":\n" +
      trame("jeton", { texte: "b" });
    const r = await lire(flux([enc.encode(t)]));
    expect(r).toEqual([
      { nom: "jeton", texte: "a" },
      { nom: "jeton", texte: "b" },
    ]);
  });

  it("ignore sans erreur un événement inconnu, une charge invalide et un champ inconnu", async () => {
    const t =
      trame("inconnu", { x: 1 }) +
      "event: jeton\ndata: pas du json\n\n" +
      "event: jeton\ndata: {\"texte\": 3}\n\n" +
      "id: 7\nretry: 100\nevent: jeton\ndata: {\"texte\":\"ok\"}\n\n";
    const r = await lire(flux([enc.encode(t)]));
    expect(r).toEqual([{ nom: "jeton", texte: "ok" }]);
  });

  it("accepte CRLF et CR, même coupés entre deux fragments, et data sur plusieurs lignes", async () => {
    const t = "event: jeton\r\ndata: {\"texte\":\r\ndata: \"x\"}\r\n\r\n";
    const octets = enc.encode(t);
    for (let coupe = 1; coupe < octets.length; coupe++) {
      const r = await lire(flux([octets.slice(0, coupe), octets.slice(coupe)]));
      expect(r).toEqual([{ nom: "jeton", texte: "x" }]);
    }
    const cr = await lire(flux([enc.encode("event: jeton\rdata: {\"texte\":\"y\"}\r\r")]));
    expect(cr).toEqual([{ nom: "jeton", texte: "y" }]);
  });

  it("abandonne une trame incomplète à la fermeture du flux", async () => {
    const r = await lire(flux([enc.encode(trame("jeton", { texte: "a" }) + 'event: jeton\ndata: {"texte":"b"}\n')]));
    expect(r).toEqual([{ nom: "jeton", texte: "a" }]);
  });

  it("reconnaît les six événements, dont retrait, erreur de refus et decision nulle", async () => {
    const t =
      trame("sources", { message_id: ID, cours: [{ id: ID, ordre: 1, type: "cours", titre: "Cours" }], web: [] }) +
      trame("retrait", { message_id: ID, motif: "sources_insuffisantes" }) +
      trame("erreur", { type: "refus", code: "REFUS_GARDE_FOU" }) +
      trame("erreur", { type: "panne", code: "RECHERCHE_INDISPONIBLE", retry_after: 5 }) +
      trame("fin", { message_id: ID, statut: "ok", decision: null, issue: "AUCUNE_SOURCE_FIABLE", web_non_consulte: false, sujet_sensible: true });
    const r = await lire(flux([enc.encode(t)]));
    expect(r.map((e) => e.nom)).toEqual(["sources", "retrait", "erreur", "erreur", "fin"]);
    expect(r[2]).toMatchObject({ type: "refus", code: "REFUS_GARDE_FOU", retryAfter: null });
    expect(r[3]).toMatchObject({ type: "panne", retryAfter: 5 });
    expect(r[4]).toMatchObject({ decision: null, issue: "AUCUNE_SOURCE_FIABLE", sujetSensible: true });
  });

  it("s'arrête et rejette avec la raison quand le signal est annulé pendant l'attente", async () => {
    let ferme = false;
    const f = new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(enc.encode(trame("jeton", { texte: "a" })));
      },
      cancel() {
        ferme = true;
      },
    });
    const c = new AbortController();
    const recus: EvenementFlux[] = [];
    const lecture = (async () => {
      for await (const e of lireEvenements(f, c.signal)) {
        recus.push(e);
        c.abort(new Error("annule"));
      }
    })();
    await expect(lecture).rejects.toThrow("annule");
    expect(recus).toHaveLength(1);
    expect(ferme).toBe(true);
  });

  it("annule un flux silencieux en pleine lecture", async () => {
    let ferme = false;
    const f = new ReadableStream<Uint8Array>({
      cancel() {
        ferme = true;
      },
    });
    const c = new AbortController();
    const lecture = lire(f, c.signal);
    setTimeout(() => c.abort(), 5);
    await expect(lecture).rejects.toBeDefined();
    expect(ferme).toBe(true);
  });

  it("un signal déjà annulé ne lit rien", async () => {
    const c = new AbortController();
    c.abort();
    await expect(lire(flux([enc.encode(SEQUENCE)]), c.signal)).rejects.toBeDefined();
  });
});
