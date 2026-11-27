// Événements du flux SSE `POST /api/v1/sessions/{id}/messages` (AD-29). Contrat : fichier de schéma
// `backend/contrats/evenements-sse.schema.json` (test de contrat : `contrat-sse.test.ts`). Aucune phrase
// d'interface dans les charges : seulement des codes ; les textes sont dans `lib/messages/`.

import type { components } from "@/lib/api/schema";

export type DecisionFlux = NonNullable<components["schemas"]["MessageReponse"]["decision"]>;
/** `reprise` : la Réponse reçue a été refusée et va être réécrite une fois (le texte reçu est à effacer). */
export type EtapeFlux = "analyse" | "recherche" | "notation" | "generation" | "verification" | "reprise";

/** Source citée : type DÉRIVÉ du schéma OpenAPI généré (`SourceCitee`), jamais redéclaré à la main. */
type SourceCitee = components["schemas"]["SourceCitee"];
// Champs à valeur par défaut côté serveur : facultatifs dans une charge SSE.
type ChampsParDefaut = "partiel" | "etat" | "image_disponible";
export type SourceCiteeFlux = Omit<SourceCitee, ChampsParDefaut> & Partial<Pick<SourceCitee, ChampsParDefaut>>;

export type EvenementFlux =
  | {
      nom: "etape";
      etape: EtapeFlux;
      decision: DecisionFlux | null;
      nbDocuments: number | null;
      nbPassages: number | null;
      /** `web` : l'étape `recherche` signale la consultation du web (story 3.11) ; absent : recherche dans les cours. */
      source?: "web";
    }
  | { nom: "jeton"; texte: string }
  | { nom: "sources"; messageId: string; cours: SourceCiteeFlux[]; web: SourceCiteeFlux[] }
  | { nom: "retrait"; messageId: string; motif: string }
  | {
      nom: "fin";
      messageId: string;
      statut: string;
      /** Nul quand aucune génération n'a eu lieu (aucun passage). */
      decision: DecisionFlux | null;
      issue: string;
      webNonConsulte: boolean;
      sujetSensible: boolean;
    }
  | { nom: "erreur"; type: "panne" | "refus"; code: string; retryAfter: number | null };

export type NomEvenementFlux = EvenementFlux["nom"];

/**
 * Codes de l'événement `erreur` connus du client (chacun a son texte dans `lib/messages/erreurs.ts`). Le test de contrat
 * les compare à l'énumération du fichier de schéma du backend : un code ajouté d'un côté seulement fait échouer le test.
 */
export const CODES_ERREUR_FLUX = [
  "FOURNISSEUR_IA_INDISPONIBLE",
  "RECHERCHE_INDISPONIBLE",
  "SESSION_SUPPRIMEE",
  "SERVICE_INDISPONIBLE",
  "COMPTE_DESACTIVE",
  "CONNEXION_EXPIREE",
  "ERREUR_INTERNE",
  "REFUS_GARDE_FOU",
  "PII_CONFIRMATION_REQUISE",
  "RATE_LIMITED",
  "IA_CREDIT_EPUISE",
] as const;

const ETAPES: readonly string[] = ["analyse", "recherche", "notation", "generation", "verification", "reprise"];
const DECISIONS: readonly string[] = ["cours", "mixte", "web"];

type Objet = Record<string, unknown>;

const estObjet = (v: unknown): v is Objet => typeof v === "object" && v !== null && !Array.isArray(v);
const estTexte = (v: unknown): v is string => typeof v === "string";
const entierOuNul = (v: unknown): number | null => (typeof v === "number" && Number.isInteger(v) ? v : null);
const decisionOuNul = (v: unknown): DecisionFlux | null =>
  estTexte(v) && DECISIONS.includes(v) ? (v as DecisionFlux) : null;
const sources = (v: unknown): SourceCiteeFlux[] =>
  Array.isArray(v) ? (v.filter((s) => estObjet(s) && estTexte(s.id) && estTexte(s.titre)) as SourceCiteeFlux[]) : [];

/**
 * Interprète la charge `data:` (déjà décodée du JSON) d'un événement nommé. Retourne `null` pour un
 * événement inconnu ou une charge qui ne respecte pas le contrat : le lecteur l'ignore sans erreur.
 */
export function interpreterEvenement(nom: string, donnees: unknown): EvenementFlux | null {
  if (!estObjet(donnees)) return null;
  switch (nom) {
    case "etape":
      if (!estTexte(donnees.etape) || !ETAPES.includes(donnees.etape)) return null;
      return {
        nom,
        etape: donnees.etape as EtapeFlux,
        decision: decisionOuNul(donnees.decision),
        nbDocuments: entierOuNul(donnees.nb_documents),
        nbPassages: entierOuNul(donnees.nb_passages),
        source: donnees.source === "web" ? "web" : undefined,
      };
    case "jeton":
      return estTexte(donnees.texte) ? { nom, texte: donnees.texte } : null;
    case "sources":
      if (!estTexte(donnees.message_id)) return null;
      return { nom, messageId: donnees.message_id, cours: sources(donnees.cours), web: sources(donnees.web) };
    case "retrait":
      if (!estTexte(donnees.message_id) || !estTexte(donnees.motif)) return null;
      return { nom, messageId: donnees.message_id, motif: donnees.motif };
    case "fin":
      if (!estTexte(donnees.message_id) || !estTexte(donnees.statut) || !estTexte(donnees.issue)) return null;
      return {
        nom,
        messageId: donnees.message_id,
        statut: donnees.statut,
        decision: decisionOuNul(donnees.decision),
        issue: donnees.issue,
        webNonConsulte: donnees.web_non_consulte === true,
        sujetSensible: donnees.sujet_sensible === true,
      };
    case "erreur":
      if ((donnees.type !== "panne" && donnees.type !== "refus") || !estTexte(donnees.code)) return null;
      return { nom, type: donnees.type, code: donnees.code, retryAfter: entierOuNul(donnees.retry_after) };
    default:
      return null;
  }
}
