"use client";

import { Component, createContext, memo, useContext, useMemo, useState, type ReactNode } from "react";
import ReactMarkdown, { type Components, type Options } from "react-markdown";
import remarkGfm from "remark-gfm";
import { Citation, numerosDeCitation } from "@/components/sources/citation";
import { ContexteSourcesReponse } from "@/components/sources/contexte-sources";
import { Toast } from "@/components/documents/toast";
import { reecrireTexteBrut, remarqueCitations } from "@/lib/sources/citations";
import type { SourceAffichee } from "@/lib/sources/presentation";
import { estUrlHttp, limiteMarkdownDepassee, remarqueHtmlEnTexte } from "@/lib/markdown-assaini";
import { TEXTES_REPONSE } from "@/lib/messages";

// Rendu Markdown ASSAINI des Réponses (AR-17), identique sur mobile et ordinateur : aucun HTML brut
// (converti en texte inerte), aucune image distante (remplacée par son texte alternatif), liens http(s)
// seulement avec `target="_blank"` et `rel="noopener noreferrer"`, tout autre schéma en texte brut. Aucun
// style en ligne (CSP de production) : tout passe par des classes.

/** Toast `role="status"` partagé, fourni une seule fois par la zone des messages. */
export const ContexteToastCopie = createContext<((message: string) => void) | null>(null);

function texteDe(noeud: ReactNode): string {
  if (typeof noeud === "string" || typeof noeud === "number") return String(noeud);
  if (Array.isArray(noeud)) return noeud.map(texteDe).join("");
  if (noeud && typeof noeud === "object" && "props" in noeud) {
    return texteDe((noeud as { props: { children?: ReactNode } }).props.children);
  }
  return "";
}

export async function copierDansLePressePapiers(texte: string): Promise<boolean> {
  try {
    if (typeof navigator === "undefined" || typeof navigator.clipboard?.writeText !== "function") return false;
    await navigator.clipboard.writeText(texte);
    return true;
  } catch {
    return false;
  }
}

function BlocDeCode({ children }: { children?: ReactNode }) {
  const annoncer = useContext(ContexteToastCopie);
  // Repli sans région partagée (rendu isolé) : toast local, monté seulement pour ce bloc.
  const [local, setLocal] = useState<{ message: string; id: number } | null>(null);
  const code = texteDe(children).replace(/\n$/, "");
  const copier = async () => {
    const message = (await copierDansLePressePapiers(code)) ? TEXTES_REPONSE.codeCopie : TEXTES_REPONSE.copieImpossible;
    if (annoncer) annoncer(message);
    else setLocal((p) => ({ message, id: (p?.id ?? 0) + 1 }));
  };
  return (
    <div className="max-w-full overflow-hidden rounded-md border border-border bg-surface">
      <div className="flex items-center justify-end border-b border-border px-1">
        <button
          type="button"
          onClick={copier}
          aria-label={TEXTES_REPONSE.copierLeCode}
          className="label inline-flex min-h-touch min-w-touch items-center justify-center rounded-md px-3 text-ink outline-none hover:bg-accent-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
        >
          {TEXTES_REPONSE.copier}
        </button>
      </div>
      <pre
        tabIndex={0}
        role="group"
        aria-label={TEXTES_REPONSE.blocDeCode}
        className="max-w-full overflow-x-auto p-3 outline-none focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus-ring"
      >
        <code className="code text-ink">{code}</code>
      </pre>
      {!annoncer && <Toast message={local?.message ?? null} identifiant={local?.id ?? 0} />}
    </div>
  );
}

const TITRE_GRAND = "text-[18px] leading-snug font-semibold text-ink";
const TITRE_PETIT = "text-[16px] leading-snug font-semibold text-ink";

const COMPOSANTS: Components = {
  // Le titre de la page est le `h1` de la vue : les titres de la Réponse commencent à `h2`.
  h1: ({ children }) => <h2 className={TITRE_GRAND}>{children}</h2>,
  h2: ({ children }) => <h3 className={TITRE_GRAND}>{children}</h3>,
  h3: ({ children }) => <h4 className={TITRE_PETIT}>{children}</h4>,
  h4: ({ children }) => <h5 className={TITRE_PETIT}>{children}</h5>,
  h5: ({ children }) => <h6 className={TITRE_PETIT}>{children}</h6>,
  h6: ({ children }) => <h6 className={TITRE_PETIT}>{children}</h6>,
  p: ({ children }) => <p className="break-words">{children}</p>,
  ul: ({ children }) => <ul className="list-disc space-y-1 pl-6">{children}</ul>,
  ol: ({ children }) => <ol className="list-decimal space-y-1 pl-6">{children}</ol>,
  li: ({ children }) => <li className="break-words">{children}</li>,
  blockquote: ({ children }) => (
    <blockquote className="border-l-2 border-border-strong pl-4 text-ink-muted">{children}</blockquote>
  ),
  hr: () => <hr className="border-border" />,
  strong: ({ children }) => <strong className="font-semibold">{children}</strong>,
  // Lien : http(s) seulement (`urlTransform` vide les autres adresses) ; sinon texte brut.
  a: ({ href, children }) =>
    estUrlHttp(href) ? (
      <a
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        className="break-words text-accent-ink underline underline-offset-2 outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
      >
        {children}
      </a>
    ) : (
      <span>{children}</span>
    ),
  // Citation [n] posée par `remarqueCitations` (`<span data-citation="1,3">`) ; tout autre `span` reste neutre.
  span: (props) => {
    const brut = (props as Record<string, unknown>)["data-citation"];
    return typeof brut === "string" ? <Citation numeros={numerosDeCitation(brut)} /> : <span>{props.children}</span>;
  },
  // Aucune image distante : son texte alternatif en tient lieu.
  img: ({ alt }) => (alt ? <span>{alt}</span> : null),
  // Le bloc de code produit son propre `<code>` : `code` ne sert qu'au code en ligne.
  pre: ({ children }) => <BlocDeCode>{children}</BlocDeCode>,
  code: ({ children }) => <code className="code rounded-sm bg-surface px-1 break-words text-ink">{children}</code>,
  // Défilement horizontal DANS le bloc du tableau, jamais dans la page.
  table: ({ children }) => (
    <div
      role="region"
      tabIndex={0}
      aria-label={TEXTES_REPONSE.tableau}
      className="max-w-full overflow-x-auto rounded-md border border-border outline-none focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus-ring"
    >
      <table className="w-max min-w-full border-collapse text-left">{children}</table>
    </div>
  ),
  th: ({ children }) => (
    <th className="border-b border-border bg-surface px-3 py-2 text-[15px] font-semibold">{children}</th>
  ),
  td: ({ children }) => <td className="border-b border-border px-3 py-2 align-top text-[15px]">{children}</td>,
};

const PLUGINS_REMARK: NonNullable<Options["remarkPlugins"]> = [[remarkGfm, { singleTilde: false }], remarqueHtmlEnTexte];
const AUCUN_NUMERO: ReadonlySet<number> = new Set();
const OPTIONS_REMARK_REHYPE: Options["remarkRehypeOptions"] = {
  footnoteLabel: TEXTES_REPONSE.notes,
  footnoteBackLabel: TEXTES_REPONSE.retourAuTexte,
};

const transformerUrl = (url: string) => (estUrlHttp(url) ? url : "");

/** Repli : le texte tel quel, sans mise en forme ni HTML (jamais interprété). */
function TexteSansMiseEnForme({ texte }: { texte: string }) {
  return (
    <div className="flex max-w-full min-w-0 flex-col gap-2">
      <p className="meta text-ink-muted">{TEXTES_REPONSE.sansMiseEnForme}</p>
      <div className="break-words whitespace-pre-wrap">{texte}</div>
    </div>
  );
}

// Un échec du rendu Markdown ne doit jamais faire tomber la page de Session : repli en texte brut.
class FrontiereMarkdown extends Component<{ texte: string; repli: () => string; children: ReactNode }, { echec: boolean }> {
  state = { echec: false };
  static getDerivedStateFromError() {
    return { echec: true };
  }
  componentDidUpdate(precedent: { texte: string }) {
    if (this.state.echec && precedent.texte !== this.props.texte) this.setState({ echec: false });
  }
  render() {
    return this.state.echec ? <TexteSansMiseEnForme texte={this.props.repli()} /> : this.props.children;
  }
}

/**
 * Contenu Markdown d'une Réponse. Un Markdown incomplet (bloc de code, tableau, gras, lien non fermés) est
 * rendu tel que l'analyseur le comprend, sans jamais casser la mise en page. Trop long ou trop imbriqué
 * (citations, listes), ou en cas d'échec du rendu : texte brut.
 */
export const ContenuMarkdown = memo(function ContenuMarkdown({
  texte,
  cle = "",
  sources,
}: {
  texte: string;
  /** Identifiant de la Réponse (citation « active » du panneau). */
  cle?: string;
  /**
   * Sources de la Réponse : `undefined` = aucun traitement des marqueurs `[n]` ; tableau (même vide) = les `[n]`
   * connus deviennent des citations, les autres sont retirés ; avant l'arrivée de `sources`, passer `[]` (masqués).
   */
  sources?: readonly SourceAffichee[];
}) {
  const traite = sources !== undefined;
  const numeros = useMemo(() => (sources ? new Set(sources.map((s) => s.ordre)) : AUCUN_NUMERO), [sources]);
  const plugins = useMemo<NonNullable<Options["remarkPlugins"]>>(
    () => (traite ? [...PLUGINS_REMARK, [remarqueCitations, { numeros }]] : PLUGINS_REMARK),
    [traite, numeros],
  );
  const contexte = useMemo(() => ({ cle, sources: sources ?? [] }), [cle, sources]);
  // Repli texte brut : marqueurs inconnus retirés, citations connues laissées en `[n]`.
  const repli = () => (traite ? reecrireTexteBrut(texte, numeros) : texte);
  if (limiteMarkdownDepassee(texte) !== null) return <TexteSansMiseEnForme texte={repli()} />;
  return (
    <FrontiereMarkdown texte={texte} repli={repli}>
      <ContexteSourcesReponse.Provider value={contexte}>
        <div className="flex max-w-full min-w-0 flex-col gap-3 break-words">
          <ReactMarkdown
            remarkPlugins={plugins}
            remarkRehypeOptions={OPTIONS_REMARK_REHYPE}
            urlTransform={transformerUrl}
            components={COMPOSANTS}
          >
            {texte}
          </ReactMarkdown>
        </div>
      </ContexteSourcesReponse.Provider>
    </FrontiereMarkdown>
  );
});
