// Lecteur de flux SSE typé. Lit un `ReadableStream` d'octets (corps d'un `fetch`, jamais `EventSource`),
// décode l'UTF-8 en continu (un caractère multi-octets coupé entre deux fragments est recomposé),
// reconstitue les trames `event:` / `data:` même coupées n'importe où, ignore les lignes de commentaire
// (`:`), les champs inconnus, les événements inconnus ou invalides. Annulation par `AbortSignal`.

import { interpreterEvenement, type EvenementFlux } from "./evenements";

/** Une trame brute : nom (`event:`) et charge (lignes `data:` jointes par un saut de ligne). */
interface Trame {
  nom: string;
  donnees: string;
}

/** Découpe progressive en lignes (LF, CR ou CRLF) puis en trames (terminées par une ligne vide). */
export class AnalyseurTrames {
  private tampon = "";
  private debut = true;
  private nom = "";
  private donnees: string[] = [];

  /** Ajoute du texte décodé ; retourne les trames complètes qu'il termine. */
  pousser(texte: string): Trame[] {
    this.tampon += texte;
    if (this.debut && this.tampon.length > 0) {
      if (this.tampon.charCodeAt(0) === 0xfeff) this.tampon = this.tampon.slice(1);
      this.debut = false;
    }
    const trames: Trame[] = [];
    let i = 0;
    for (;;) {
      let fin = -1;
      for (let j = i; j < this.tampon.length; j++) {
        const c = this.tampon[j];
        if (c === "\n" || c === "\r") {
          fin = j;
          break;
        }
      }
      if (fin === -1) break;
      // Un CR en bout de tampon peut précéder un LF du fragment suivant : on attend.
      if (this.tampon[fin] === "\r" && fin === this.tampon.length - 1) break;
      const ligne = this.tampon.slice(i, fin);
      i = this.tampon[fin] === "\r" && this.tampon[fin + 1] === "\n" ? fin + 2 : fin + 1;
      const trame = this.ligne(ligne);
      if (trame) trames.push(trame);
    }
    this.tampon = this.tampon.slice(i);
    return trames;
  }

  /** Fin du flux : un CR final qui attendait un éventuel LF est un terminateur de ligne. */
  terminer(): Trame[] {
    return this.tampon.endsWith("\r") ? this.pousser("\n") : [];
  }

  private ligne(ligne: string): Trame | null {
    if (ligne === "") {
      const trame = this.donnees.length > 0 ? { nom: this.nom, donnees: this.donnees.join("\n") } : null;
      this.nom = "";
      this.donnees = [];
      return trame;
    }
    if (ligne.startsWith(":")) return null; // commentaire (maintien de connexion)
    const deuxPoints = ligne.indexOf(":");
    const champ = deuxPoints === -1 ? ligne : ligne.slice(0, deuxPoints);
    let valeur = deuxPoints === -1 ? "" : ligne.slice(deuxPoints + 1);
    if (valeur.startsWith(" ")) valeur = valeur.slice(1);
    if (champ === "event") this.nom = valeur;
    else if (champ === "data") this.donnees.push(valeur);
    // `id`, `retry` et champs inconnus : ignorés. Une trame incomplète à la fermeture du flux est abandonnée.
    return null;
  }
}

function typer(trame: Trame): EvenementFlux | null {
  let charge: unknown;
  try {
    charge = JSON.parse(trame.donnees);
  } catch {
    return null; // charge illisible : ignorée sans casser le lecteur
  }
  return interpreterEvenement(trame.nom, charge);
}

/**
 * Événements typés du flux, dans l'ordre. Se termine à la fermeture du flux. Si `signal` est annulé, le
 * flux est fermé et la promesse est rejetée avec `signal.reason` (comme `fetch`).
 */
export async function* lireEvenements(
  flux: ReadableStream<Uint8Array>,
  signal?: AbortSignal,
): AsyncGenerator<EvenementFlux, void, void> {
  const lecteur = flux.getReader();
  const decodeur = new TextDecoder("utf-8");
  const analyseur = new AnalyseurTrames();
  const surAnnulation = () => {
    void lecteur.cancel().catch(() => undefined);
  };
  if (signal?.aborted) surAnnulation();
  signal?.addEventListener("abort", surAnnulation, { once: true });
  try {
    for (;;) {
      if (signal?.aborted) throw signal.reason;
      let lecture: ReadableStreamReadResult<Uint8Array>;
      try {
        lecture = await lecteur.read();
      } catch (e) {
        if (signal?.aborted) throw signal.reason;
        throw e;
      }
      if (signal?.aborted) throw signal.reason;
      const texte = lecture.done ? decodeur.decode() : decodeur.decode(lecture.value, { stream: true });
      for (const trame of analyseur.pousser(texte)) {
        const evenement = typer(trame);
        if (evenement) yield evenement;
      }
      if (lecture.done) {
        for (const trame of analyseur.terminer()) {
          const evenement = typer(trame);
          if (evenement) yield evenement;
        }
        return;
      }
    }
  } finally {
    signal?.removeEventListener("abort", surAnnulation);
    void lecteur.cancel().catch(() => undefined);
  }
}
