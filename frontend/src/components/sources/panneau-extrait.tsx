"use client";

import {
  useContext,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type PointerEvent as EvenementPointeur,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { ChevronLeft, ChevronRight, ExternalLink, Globe, Sparkles, X, type LucideIcon } from "lucide-react";
import { elementsFocalisables } from "@/components/coquille/focus";
import { ImageAgrandie, ImageDePage, useImagePage } from "@/components/sources/image-page";
import { NoteDocumentSupprime } from "@/components/sources/note-document-supprime";
import {
  ContextePanneau,
  useModePanneau,
  type ControlePanneau,
  type ModePanneau,
  type PanneauOuvert,
} from "@/components/sources/contexte-sources";
import { echapIgnore, useCouche } from "@/lib/couches";
import { TEXTES_SOURCES } from "@/lib/messages";
import {
  domaineWeb,
  estDocumentSupprime,
  indexNavigable,
  nomAccessibleSource,
  numeroDePage,
  sectionDe,
  titreAffiche,
  urlWebSure,
} from "@/lib/sources/presentation";
import { cn } from "@/lib/utils";

/** Glissement (px) vers le bas qui ferme la feuille, vers le haut qui l'agrandit ; en dessous, c'est un simple appui. */
const SEUIL_FERMETURE_PX = 80;
const SEUIL_AGRANDIR_PX = 40;
const SEUIL_APPUI_PX = 6;

function estEditable(cible: EventTarget | null): boolean {
  if (!(cible instanceof HTMLElement)) return false;
  return cible.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(cible.tagName);
}

function BoutonIcone({
  libelle,
  icone: Icone,
  surClic,
  inactif = false,
  direction,
}: {
  libelle: string;
  icone: LucideIcon;
  surClic: () => void;
  /** Bouton sans effet (début ou fin de liste) mais qui garde le focus : `aria-disabled`, jamais `disabled`. */
  inactif?: boolean;
  direction?: "precedente" | "suivante";
}) {
  return (
    <button
      type="button"
      aria-label={libelle}
      aria-disabled={inactif ? "true" : undefined}
      data-direction={direction}
      onClick={() => {
        if (!inactif) surClic();
      }}
      className={cn(
        "inline-flex size-touch shrink-0 items-center justify-center rounded-md text-ink outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring",
        inactif && "opacity-50",
      )}
    >
      <Icone aria-hidden="true" className="size-4 [stroke-width:1.75]" />
    </button>
  );
}

// Corps de l'Extrait. Quatre cas : Extrait exact (surligné et souligné, jamais seul sur la couleur), Extrait
// partiel (« … » aux extrémités et mention), description générée d'une page visuelle (jamais entre guillemets ni
// surlignée comme un extrait exact : fond `surface`, trait gauche pointillé), Extrait indisponible. Les textes
// viennent du serveur : ils sont rendus comme TEXTE par React (échappés), jamais comme HTML.
function CorpsExtrait({
  source,
  image,
}: {
  source: PanneauOuvert["sources"][number];
  /** Image de la page citée (story 3.10), sous l'Extrait. */
  image: ReactNode;
}) {
  const extrait = typeof source.extrait === "string" && source.extrait.trim() !== "" ? source.extrait : null;
  const partiel = extrait !== null && source.partiel === true;
  const visuel = source.type === "visuel";
  return (
    <div className="flex flex-col gap-3">
      <div data-testid="emplacement-image-page">{image}</div>
      {extrait === null ? (
        <p className="answer text-ink-muted">{TEXTES_SOURCES.extraitIndisponible}</p>
      ) : (
        <>
          <p className="label flex items-center gap-1.5 text-ink-muted">
            {visuel && <Sparkles aria-hidden="true" className="size-4 shrink-0 [stroke-width:1.75]" />}
            {visuel ? TEXTES_SOURCES.descriptionPageVisuelle : TEXTES_SOURCES.extraitUtilise}
          </p>
          {visuel ? (
            <p
              data-testid="description-page"
              className="answer rounded-sm border-l-2 border-dashed border-border-strong bg-surface px-4 py-2 break-words whitespace-pre-wrap text-ink"
            >
              {partiel ? "… " : ""}
              {extrait}
              {partiel ? " …" : ""}
            </p>
          ) : (
            <p data-testid="extrait" className="answer break-words whitespace-pre-wrap text-ink">
              {partiel ? "… " : ""}
              <span
                data-testid="extrait-surligne"
                className="rounded-sm bg-accent-soft text-ink underline decoration-accent-vis decoration-2 underline-offset-4 [box-decoration-break:clone]"
              >
                {extrait}
              </span>
              {partiel ? " …" : ""}
            </p>
          )}
          {partiel && <p className="meta text-ink-muted">{TEXTES_SOURCES.extraitPartiel}</p>}
        </>
      )}
      {/* Aucun bouton de téléchargement ni aperçu du fichier : seulement cette mention. */}
      <p className="meta text-ink-muted">{TEXTES_SOURCES.documentNonTelechargeable}</p>
    </div>
  );
}

// Panneau léger d'une Source WEB (story 3.11) : extrait court fourni par la recherche web, « Extrait partiel » s'il
// est coupé, bouton « Ouvrir » (lien `http(s)` seulement, nouvel onglet). Titre et extrait sont des DONNÉES rendues
// comme TEXTE ; aucune image distante, aucune image de page ni description.
function CorpsWeb({ source }: { source: PanneauOuvert["sources"][number] }) {
  const extrait = typeof source.extrait_web === "string" && source.extrait_web.trim() !== "" ? source.extrait_web : null;
  const partiel = extrait !== null && source.partiel === true;
  const url = urlWebSure(source);
  return (
    <div data-testid="corps-web" className="flex flex-col gap-3">
      <p className="meta flex items-center gap-1.5 text-ink-muted">
        <Globe aria-hidden="true" className="size-4 shrink-0 [stroke-width:1.75]" />
        {TEXTES_SOURCES.horsDesCours}
      </p>
      {extrait === null ? (
        <p className="answer text-ink-muted">{TEXTES_SOURCES.extraitWebIndisponible}</p>
      ) : (
        <>
          <p className="label text-ink-muted">{TEXTES_SOURCES.extraitWeb}</p>
          <p data-testid="extrait-web" className="answer border-l-2 border-dashed border-border-strong bg-surface px-4 py-2 break-words whitespace-pre-wrap text-ink">
            {extrait}
          </p>
          {partiel && <p className="meta text-ink-muted">{TEXTES_SOURCES.extraitPartielWeb}</p>}
        </>
      )}
      {url !== null ? (
        <a
          href={url}
          target="_blank"
          rel="noopener noreferrer"
          referrerPolicy="no-referrer"
          data-testid="ouvrir-web"
          className="inline-flex min-h-touch w-fit items-center gap-2 rounded-md border border-border-strong px-4 text-ink outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
        >
          {TEXTES_SOURCES.ouvrirLien}
          <ExternalLink aria-hidden="true" className="size-4 shrink-0 [stroke-width:1.75]" />
          <span className="sr-only">, {TEXTES_SOURCES.lienExterne}</span>
        </a>
      ) : (
        <p data-testid="lien-inactif" className="meta text-ink-muted">
          {TEXTES_SOURCES.lienIndisponible}
        </p>
      )}
    </div>
  );
}

function Panneau({ controle, ouvert, mode }: { controle: ControlePanneau; ouvert: PanneauOuvert; mode: ModePanneau }) {
  const estSommet = useCouche(true); // monté seulement quand le panneau est ouvert (UX-DR66)
  const idTitre = useId();
  const conteneur = useRef<HTMLDivElement>(null);
  const titre = useRef<HTMLHeadingElement>(null);
  const [etendu, setEtendu] = useState(false);
  const feuille = mode === "feuille";
  const source = ouvert.sources[ouvert.index];
  const page = numeroDePage(source.page_ou_section);
  const section = sectionDe(source.page_ou_section);
  // Précédent/Suivant sautent les Sources « document supprimé » (story 3.14) : jamais de panneau pour elles.
  const precedent = indexNavigable(ouvert.sources, ouvert.index, -1);
  const suivant = indexNavigable(ouvert.sources, ouvert.index, 1);
  const web = source.type === "web";

  const [hote] = useState<HTMLDivElement | null>(() =>
    typeof document === "undefined" ? null : document.createElement("div"),
  );
  useLayoutEffect(() => {
    if (!hote) return;
    document.body.appendChild(hote);
    return () => hote.remove();
  }, [hote]);
  useEffect(() => {
    if (!feuille || !hote) return;
    const rendus = Array.from(document.body.children).filter((el) => el !== hote && !el.hasAttribute("inert"));
    rendus.forEach((el) => el.setAttribute("inert", ""));
    return () => rendus.forEach((el) => el.removeAttribute("inert"));
  }, [feuille, hote]);

  // Image de la page (story 3.10) : chargée avec le panneau, conservée en passant au mode image et inversement.
  const [etatImage, reessayerImage] = useImagePage(controle.sessionId, source.id, !web && source.image_disponible === true);
  const altImage = (() => {
    const description = typeof source.description_page === "string" ? source.description_page.trim() : "";
    return description !== "" ? description : TEXTES_SOURCES.altImagePage(page, titreAffiche(source));
  })();
  const boutonAgrandir = useRef<HTMLButtonElement>(null);
  const boutonRetour = useRef<HTMLButtonElement>(null);
  const rendreFocusAgrandir = useRef(false);
  const [modeImage, setModeImage] = useState(false);
  // Changer de Source réinitialise le mode image (et son zoom, local au mode).
  const [sourceSuivie, setSourceSuivie] = useState(source.id);
  if (sourceSuivie !== source.id) {
    setSourceSuivie(source.id);
    setModeImage(false);
  }
  const agrandi = modeImage && etatImage.etat === "prete";
  const quitterImage = () => {
    rendreFocusAgrandir.current = true;
    setModeImage(false);
  };
  // Le focus revient à « Agrandir » quand on quitte le mode image par « Retour » ou Échap.
  useEffect(() => {
    if (agrandi || !rendreFocusAgrandir.current) return;
    rendreFocusAgrandir.current = false;
    boutonAgrandir.current?.focus();
  }, [agrandi]);

  const courant = useRef({ controle, ouvert, feuille, agrandi, quitterImage });
  useEffect(() => {
    courant.current = { controle, ouvert, feuille, agrandi, quitterImage };
  });

  // Le focus entre dans le panneau à l'ouverture et revient au déclencheur à la fermeture.
  useEffect(() => {
    titre.current?.focus();
    const retour = controle.declencheur;
    return () => {
      const el = retour.current;
      // Déclencheur disparu (la Réponse a été remplacée) : focus sur un élément stable, jamais perdu sur <body>.
      if (el && el.isConnected) el.focus();
      else controle.repliFocus()?.focus();
    };
    // Une seule fois par ouverture (le panneau est démonté à la fermeture).
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Dès 1240 px le panneau POUSSE la colonne de lecture : l'attribut est lu par `pousse-par-panneau` (globals.css).
  useEffect(() => {
    if (mode !== "pousse") return;
    const racine = document.documentElement;
    racine.setAttribute("data-panneau-extrait", "");
    return () => racine.removeAttribute("data-panneau-extrait");
  }, [mode]);

  // Clavier : Échap ferme d'abord le panneau (UX-DR66) ; flèches gauche et droite parcourent les Sources quand le
  // focus est dans le panneau (jamais pendant la saisie d'une question) ; dans la feuille, Tab est piégé.
  useEffect(() => {
    const surTouche = (e: KeyboardEvent) => {
      const { controle: c, ouvert: o, feuille: f, agrandi: a, quitterImage: quitter } = courant.current;
      const zone = conteneur.current;
      if (e.key === "Escape") {
        // Un seul niveau par Échap : un événement déjà traité (menu, dialogue) ou une composition IME est ignoré ;
        // `preventDefault` seulement parce que le panneau se ferme (la story 3.13 ignore un Échap traité).
        // Seule la couche la plus récente se ferme (pile `lib/couches`).
        if (echapIgnore(e) || !estSommet()) return;
        e.preventDefault();
        // Premier Échap : quitte le mode image ; le suivant ferme le panneau.
        if (a) quitter();
        else c.fermer();
        return;
      }
      if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && zone && e.target instanceof Node) {
        // Mode image : les flèches défilent dans l'image (jamais Source précédente ou suivante).
        if (a || e.defaultPrevented) return;
        if (!zone.contains(e.target) || estEditable(e.target) || e.altKey || e.ctrlKey || e.metaKey) return;
        e.preventDefault();
        const cible = indexNavigable(o.sources, o.index, e.key === "ArrowRight" ? 1 : -1);
        if (cible !== null) c.aller(cible);
        return;
      }
      if (e.key !== "Tab" || !f || !zone) return;
      const liste = elementsFocalisables(zone);
      if (liste.length === 0) {
        e.preventDefault();
        return;
      }
      const premier = liste[0];
      const dernier = liste[liste.length - 1];
      const actuel = document.activeElement;
      if (!zone.contains(actuel)) {
        e.preventDefault();
        premier.focus();
      } else if (e.shiftKey && (actuel === premier || actuel === zone || actuel === titre.current)) {
        e.preventDefault();
        dernier.focus();
      } else if (!e.shiftKey && actuel === dernier) {
        e.preventDefault();
        premier.focus();
      }
    };
    document.addEventListener("keydown", surTouche);
    return () => document.removeEventListener("keydown", surTouche);
  }, [estSommet]);

  // Glissement de la poignée (feuille) : vers le bas ferme, vers le haut agrandit. La translation suit le doigt par
  // l'API CSSOM (`element.style`), jamais par un attribut `style` injecté : compatible avec la CSP.
  const depart = useRef<number | null>(null);
  const surDebutGlissement = (e: EvenementPointeur<HTMLDivElement>) => {
    // La capture ne commence que sur la zone de la poignée (jamais sur un autre élément).
    if (e.target !== e.currentTarget && !(e.target as HTMLElement).closest('[data-testid="poignee"]')) return;
    depart.current = e.clientY;
    try {
      e.currentTarget.setPointerCapture?.(e.pointerId);
    } catch {
      /* capture indisponible : le glissement fonctionne sans */
    }
  };
  const surGlissement = (e: EvenementPointeur<HTMLDivElement>) => {
    if (depart.current === null || !conteneur.current) return;
    const dy = e.clientY - depart.current;
    conteneur.current.style.transform = dy > 0 ? `translateY(${dy}px)` : "";
  };
  const surFinGlissement = (e: EvenementPointeur<HTMLDivElement>) => {
    if (depart.current === null) return;
    const dy = e.clientY - depart.current;
    depart.current = null;
    if (conteneur.current) conteneur.current.style.transform = "";
    if (dy > SEUIL_FERMETURE_PX) controle.fermer();
    else if (dy < -SEUIL_AGRANDIR_PX) setEtendu(true);
    // Appui (sans glissement) : basculer ici ; avec capture du pointeur le `click` n'atteint pas le bouton.
    else if (Math.abs(dy) <= SEUIL_APPUI_PX) setEtendu((v) => !v);
  };
  const surAnnulationGlissement = () => {
    depart.current = null;
    if (conteneur.current) conteneur.current.style.transform = "";
  };

  const lignePage = page !== null ? TEXTES_SOURCES.page(page) : TEXTES_SOURCES.pageIndisponible;
  const matiere = typeof source.matiere === "string" && source.matiere !== "" ? source.matiere : null;

  const contenu = (
    <>
      {feuille && (
        // Voile : un appui ferme la feuille. Décoratif (la fermeture au clavier passe par Échap et le bouton).
        <div
          data-testid="voile-extrait"
          aria-hidden="true"
          onClick={controle.fermer}
          className="anim-voile fixed inset-0 z-50 bg-scrim"
        />
      )}
      <div
        ref={conteneur}
        role="dialog"
        aria-modal={feuille ? "true" : undefined}
        aria-labelledby={idTitre}
        tabIndex={-1}
        data-testid="panneau-extrait"
        data-mode={mode}
        data-etendu={feuille && etendu ? "" : undefined}
        className={cn(
          "fixed z-50 flex min-h-0 flex-col bg-surface-raised outline-none",
          feuille
            ? cn(
                "elev-2 anim-feuille inset-x-0 bottom-0 rounded-t-lg border-t border-border transition-[height] duration-200 motion-reduce:transition-none",
                etendu ? "h-[92dvh]" : "h-[70dvh]",
              )
            : "inset-y-0 right-0 w-panel max-w-full border-l border-border",
          mode === "volet" && "elev-2 anim-volet",
          mode === "pousse" && "anim-volet",
        )}
      >
        {feuille && (
          <div
            data-testid="zone-poignee"
            onPointerDown={surDebutGlissement}
            onPointerMove={surGlissement}
            onPointerUp={surFinGlissement}
            onPointerCancel={surAnnulationGlissement}
            className="flex min-h-touch shrink-0 touch-none items-center justify-center"
          >
            <button
              type="button"
              aria-label={etendu ? TEXTES_SOURCES.reduire : TEXTES_SOURCES.agrandir}
              aria-expanded={etendu}
              data-testid="poignee"
              onClick={(e) => {
                // Clic au pointeur (`detail` > 0) : déjà traité à la levée du doigt ; clavier (`detail` = 0) : ici.
                if (e.detail === 0) setEtendu((v) => !v);
              }}
              className="group inline-flex h-touch w-touch items-center justify-center rounded-md outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
            >
              <span aria-hidden="true" className="block h-1 w-9 rounded-full bg-border-strong" />
            </button>
          </div>
        )}
        <header className="flex shrink-0 items-start gap-2 border-b border-border px-4 pb-3 pt-3">
          <div className="min-w-0 flex-1">
            <p className="meta text-ink-muted">
              {web ? TEXTES_SOURCES.etiquetteSourceWeb(source.ordre) : TEXTES_SOURCES.etiquetteSource(source.ordre)}
            </p>
            <h2 id={idTitre} ref={titre} tabIndex={-1} className="title break-words text-ink outline-none">
              {titreAffiche(source)}
            </h2>
            {web ? (
              <p data-testid="domaine-web" className="meta text-ink-muted">
                {domaineWeb(source)}
              </p>
            ) : (
              <p className="meta text-ink-muted">
                {matiere !== null && <span>{matiere} · </span>}
                <span>{lignePage}</span>
                {page !== null && section && <span> · {section}</span>}
              </p>
            )}
          </div>
          <div className="flex shrink-0 items-center">
            <BoutonIcone
              libelle={TEXTES_SOURCES.precedente}
              icone={ChevronLeft}
              direction="precedente"
              inactif={precedent === null}
              surClic={() => precedent !== null && controle.aller(precedent)}
            />
            <BoutonIcone
              libelle={TEXTES_SOURCES.suivante}
              icone={ChevronRight}
              direction="suivante"
              inactif={suivant === null}
              surClic={() => suivant !== null && controle.aller(suivant)}
            />
            <BoutonIcone libelle={TEXTES_SOURCES.fermer} icone={X} surClic={controle.fermer} />
          </div>
        </header>
        {/* Annonce du changement de Source (Précédent/Suivant gardent le focus). */}
        <p role="status" className="sr-only">
          {nomAccessibleSource(source)}
        </p>
        {agrandi && etatImage.etat === "prete" ? (
          <ImageAgrandie url={etatImage.url} alt={altImage} surRetour={quitterImage} boutonRetour={boutonRetour} />
        ) : (
          <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4">
            {web ? (
              <CorpsWeb source={source} />
            ) : (
              <CorpsExtrait
                source={source}
                image={
                  <ImageDePage
                    etat={etatImage}
                    alt={altImage}
                    surAgrandir={() => setModeImage(true)}
                    surReessayer={reessayerImage}
                    boutonAgrandir={boutonAgrandir}
                  />
                }
              />
            )}
          </div>
        )}
      </div>
    </>
  );
  // Rendu dans un hôte propre de <body> : en mode feuille, le reste de la page est rendu `inert` (rien n'est
  // atteignable ni lu derrière la feuille modale) sans toucher au panneau lui-même.
  return hote ? createPortal(contenu, hote) : null;
}

/** Panneau d'extrait de la Session : volet, panneau poussé ou feuille du bas selon la largeur. Un seul à la fois. */
export function PanneauExtrait() {
  const controle = useContext(ContextePanneau);
  const mode = useModePanneau();
  if (!controle || !controle.ouvert) return null;
  // Source « document supprimé » (story 3.14) : aucun panneau d'extrait, une courte note à sa place (un seul élément à la
  // fois : la note remplace le panneau ouvert sur une autre Source, sans l'empiler).
  const source = controle.ouvert.sources[controle.ouvert.index];
  if (estDocumentSupprime(source)) return <NoteDocumentSupprime key={source.id} controle={controle} source={source} />;
  return <Panneau controle={controle} ouvert={controle.ouvert} mode={mode} />;
}
