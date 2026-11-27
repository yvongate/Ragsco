"use client";

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent as EvenementClavier,
  type PointerEvent as EvenementPointeur,
  type RefObject,
} from "react";
import { ArrowLeft, Maximize2, Minus, Plus, RotateCcw, type LucideIcon } from "lucide-react";
import { lireImagePage } from "@/lib/sessions/image";
import { TEXTES_SOURCES } from "@/lib/messages";
import { cn } from "@/lib/utils";

// Image de la page citée (story 3.10). Chargée par `fetch` avec le jeton (une balise `img` ne peut pas envoyer
// l'en-tête) puis affichée par une URL d'objet `blob:` LOCALE : jamais une URL partageable, révoquée à la
// fermeture, au changement de Source et au démontage. Aucun téléchargement, aucun lien, aucun nouvel onglet.

export type EtatImagePage =
  | { etat: "absente" }
  | { etat: "chargement" }
  | { etat: "erreur" }
  | { etat: "prete"; url: string };

interface Resultat {
  cle: string;
  url: string | null; // nul : erreur de chargement
}

/** Charge l'image de la Source ; annule et révoque au changement de Source, à la fermeture et au démontage. */
export function useImagePage(
  sessionId: string | null,
  sourceId: string,
  disponible: boolean,
): [EtatImagePage, () => void] {
  const [resultat, setResultat] = useState<Resultat | null>(null);
  // Nouvel essai après une erreur : relance le chargement sans fermer le panneau.
  const [essai, setEssai] = useState(0);
  const reessayer = useCallback(() => setEssai((n) => n + 1), []);
  const actif = disponible && sessionId !== null;
  useEffect(() => {
    if (!actif || sessionId === null) return;
    const cle = `${sessionId}/${sourceId}`;
    const annulation = new AbortController();
    let url: string | null = null;
    lireImagePage(sessionId, sourceId, annulation.signal).then(
      (blob) => {
        // Réponse tardive (autre Source, panneau fermé) : ignorée, aucune URL d'objet créée.
        if (annulation.signal.aborted) return;
        url = URL.createObjectURL(blob);
        setResultat({ cle, url });
      },
      () => {
        if (!annulation.signal.aborted) setResultat({ cle, url: null });
      },
    );
    return () => {
      annulation.abort();
      if (url !== null) URL.revokeObjectURL(url);
      // L'URL révoquée ne doit jamais être réutilisée si l'on revient sur cette Source.
      setResultat((r) => (r !== null && r.cle === cle ? null : r));
    };
  }, [actif, sessionId, sourceId, essai]);

  let etat: EtatImagePage;
  if (!actif) etat = { etat: "absente" };
  else if (resultat === null || resultat.cle !== `${sessionId}/${sourceId}`) etat = { etat: "chargement" };
  else etat = resultat.url === null ? { etat: "erreur" } : { etat: "prete", url: resultat.url };
  return [etat, reessayer];
}

const BOUTON =
  "inline-flex shrink-0 items-center justify-center gap-1.5 rounded-md text-ink outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring";

/** Image de la page sous l'Extrait : squelette de la taille finale, image, ou message d'erreur. */
export function ImageDePage({
  etat,
  alt,
  surAgrandir,
  surReessayer,
  boutonAgrandir,
}: {
  etat: EtatImagePage;
  alt: string;
  surAgrandir: () => void;
  surReessayer: () => void;
  boutonAgrandir: RefObject<HTMLButtonElement | null>;
}) {
  if (etat.etat === "absente") return null;
  if (etat.etat === "erreur") {
    return (
      <div className="flex flex-col items-start gap-1">
        <p data-testid="image-page-erreur" className="meta text-ink-muted">
          {TEXTES_SOURCES.imagePageIndisponible}
        </p>
        <button
          type="button"
          data-testid="reessayer-image"
          onClick={surReessayer}
          className={cn(BOUTON, "min-h-touch px-3")}
        >
          <RotateCcw aria-hidden="true" className="size-4 [stroke-width:1.75]" />
          {TEXTES_SOURCES.reessayerImage}
        </button>
      </div>
    );
  }
  return (
    <div className="flex flex-col items-start gap-2">
      {/* Cadre de taille fixe (4/3) pour le squelette comme pour l'image : aucun saut de mise en page. */}
      <div
        data-testid="cadre-image-page"
        onClick={etat.etat === "prete" ? surAgrandir : undefined}
        className={cn(
          "relative aspect-[4/3] w-full overflow-hidden rounded-md border border-border bg-surface",
          etat.etat === "prete" && "cursor-zoom-in",
        )}
      >
        {etat.etat === "chargement" ? (
          <>
            <div
              data-testid="squelette-image-page"
              className="absolute inset-0 animate-pulse bg-surface motion-reduce:animate-none"
            />
            <p role="status" className="sr-only">
              {TEXTES_SOURCES.imagePageChargement}
            </p>
          </>
        ) : (
          // eslint-disable-next-line @next/next/no-img-element -- URL d'objet locale : next/image n'a pas de sens ici
          <img
            src={etat.url}
            alt={alt}
            draggable={false}
            data-testid="image-page"
            className="size-full select-none object-contain"
          />
        )}
      </div>
      {etat.etat === "prete" && (
        <button
          type="button"
          ref={boutonAgrandir}
          data-testid="agrandir-image"
          onClick={surAgrandir}
          className={cn(BOUTON, "min-h-touch px-3")}
        >
          <Maximize2 aria-hidden="true" className="size-4 [stroke-width:1.75]" />
          {TEXTES_SOURCES.agrandirImage}
        </button>
      )}
    </div>
  );
}

export const PALIERS_ZOOM = [100, 125, 150, 200, 250, 300, 400] as const;
const ZOOM_MIN = 100;
const ZOOM_MAX = 400;
const PAS_DEFILEMENT_PX = 48;
const DELAI_DOUBLE_TAP_MS = 300;
const DISTANCE_DOUBLE_TAP_PX = 30;
const DEPLACEMENT_APPUI_PX = 10;
/** Annonce du niveau de zoom : après un court délai sans changement (jamais à chaque pas d'un pincement). */
const DELAI_ANNONCE_MS = 600;
/** Tolérance de comparaison aux bornes (zoom flottant) et calage à 100 % ou 400 % en fin de geste. */
const TOLERANCE_ZOOM = 0.5;
const CALAGE_ZOOM = 2;
const caler = (z: number) => (z <= ZOOM_MIN + CALAGE_ZOOM ? ZOOM_MIN : z >= ZOOM_MAX - CALAGE_ZOOM ? ZOOM_MAX : z);

const borner = (z: number) => Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, z));
const palierSuivant = (z: number) => PALIERS_ZOOM.find((p) => p > z + 0.5) ?? ZOOM_MAX;
const palierPrecedent = (z: number) => [...PALIERS_ZOOM].reverse().find((p) => p < z - 0.5) ?? ZOOM_MIN;

function BoutonZoom({
  libelle,
  icone: Icone,
  inactif,
  surClic,
}: {
  libelle: string;
  icone: LucideIcon;
  inactif: boolean;
  surClic: () => void;
}) {
  return (
    <button
      type="button"
      aria-label={libelle}
      aria-disabled={inactif ? "true" : undefined}
      onClick={() => {
        if (!inactif) surClic();
      }}
      className={cn(BOUTON, "size-touch", inactif && "opacity-50")}
    >
      <Icone aria-hidden="true" className="size-4 [stroke-width:1.75]" />
    </button>
  );
}

/**
 * Mode image du panneau : l'image occupe la zone du panneau (aucune couche empilée). Zoom de 100 % à 400 % par
 * boutons, clavier (+, −, 0, flèches), pincement à deux doigts et double tap ; défilement dans l'image. La largeur
 * de l'image est posée par l'API CSSOM (`element.style`) : jamais d'attribut `style` (CSP).
 */
export function ImageAgrandie({
  url,
  alt,
  surRetour,
  boutonRetour,
}: {
  url: string;
  alt: string;
  surRetour: () => void;
  boutonRetour: RefObject<HTMLButtonElement | null>;
}) {
  const [zoom, setZoom] = useState<number>(ZOOM_MIN);
  const zoneDefilement = useRef<HTMLDivElement>(null);
  const image = useRef<HTMLImageElement>(null);
  const zoomPrecedent = useRef<number>(ZOOM_MIN);
  const zoomCourant = useRef<number>(ZOOM_MIN);
  const pointeurs = useRef(new Map<number, { x: number; y: number }>());
  const pincement = useRef<{ distance: number; zoom: number } | null>(null);
  const geste = useRef({ multi: false, deplace: false });
  const dernierTap = useRef<{ t: number; x: number; y: number } | null>(null);
  const [annonce, setAnnonce] = useState("");
  const derniereAnnonce = useRef<number>(ZOOM_MIN);

  // Le focus passe au bouton « Retour » à l'entrée dans le mode image.
  useEffect(() => {
    boutonRetour.current?.focus();
  }, [boutonRetour]);

  // Annonce différée : rien à l'entrée dans le mode image, une seule annonce finale pour un pincement continu.
  useEffect(() => {
    const minuteur = setTimeout(() => {
      const arrondi = Math.round(zoom);
      if (arrondi === derniereAnnonce.current) return;
      derniereAnnonce.current = arrondi;
      setAnnonce(TEXTES_SOURCES.zoomNiveau(arrondi));
    }, DELAI_ANNONCE_MS);
    return () => clearTimeout(minuteur);
  }, [zoom]);

  // Largeur de l'image (CSSOM) ; le centre visible est conservé pendant le zoom.
  useLayoutEffect(() => {
    const img = image.current;
    const zone = zoneDefilement.current;
    if (!img) return;
    const avant = zoomPrecedent.current;
    if (zone && avant !== zoom && zone.clientWidth > 0) {
      const rapport = zoom / avant;
      const cx = zone.scrollLeft + zone.clientWidth / 2;
      const cy = zone.scrollTop + zone.clientHeight / 2;
      img.style.width = `${zoom}%`;
      zone.scrollLeft = cx * rapport - zone.clientWidth / 2;
      zone.scrollTop = cy * rapport - zone.clientHeight / 2;
    } else {
      img.style.width = `${zoom}%`;
    }
    zoomPrecedent.current = zoom;
  }, [zoom]);

  const changer = (z: number) => {
    const v = borner(z);
    zoomCourant.current = v;
    setZoom(v);
  };

  const surTouche = (e: EvenementClavier<HTMLDivElement>) => {
    if (e.ctrlKey || e.metaKey || e.altKey || e.nativeEvent.isComposing) return; // Ctrl + : zoom du navigateur
    const zone = zoneDefilement.current;
    if (e.key === "+" || e.key === "=") {
      e.preventDefault();
      changer(palierSuivant(zoomCourant.current));
    } else if (e.key === "-" || e.key === "_" || e.key === "−") {
      e.preventDefault();
      changer(palierPrecedent(zoomCourant.current));
    } else if (e.key === "0") {
      e.preventDefault();
      changer(ZOOM_MIN);
    } else if (
      zone &&
      e.target === zone &&
      (e.key === "ArrowLeft" || e.key === "ArrowRight" || e.key === "ArrowUp" || e.key === "ArrowDown")
    ) {
      // Flèches : défilement dans l'image (jamais Source précédente ou suivante pendant le mode image).
      e.preventDefault();
      const left = e.key === "ArrowLeft" ? -PAS_DEFILEMENT_PX : e.key === "ArrowRight" ? PAS_DEFILEMENT_PX : 0;
      const top = e.key === "ArrowUp" ? -PAS_DEFILEMENT_PX : e.key === "ArrowDown" ? PAS_DEFILEMENT_PX : 0;
      if (typeof zone.scrollBy === "function") zone.scrollBy({ left, top });
      else {
        zone.scrollLeft += left;
        zone.scrollTop += top;
      }
    }
  };

  const distance = () => {
    const [a, b] = [...pointeurs.current.values()];
    return Math.hypot(a.x - b.x, a.y - b.y);
  };
  const finDeGeste = () => {
    geste.current.multi = false;
    const calee = caler(zoomCourant.current);
    if (calee !== zoomCourant.current) changer(calee);
  };
  const surAppui = (e: EvenementPointeur<HTMLDivElement>) => {
    const z = e.currentTarget;
    // Appui sur la barre de défilement (la cible est la zone, hors de son contenu) : ignoré.
    if (e.target === z && z.clientWidth > 0) {
      const r = z.getBoundingClientRect();
      if (e.clientX - r.left >= z.clientWidth || e.clientY - r.top >= z.clientHeight) return;
    }
    // Un troisième doigt est ignoré.
    if (!pointeurs.current.has(e.pointerId) && pointeurs.current.size >= 2) return;
    try {
      z.setPointerCapture?.(e.pointerId);
    } catch {
      /* capture indisponible : le geste fonctionne sans */
    }
    pointeurs.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointeurs.current.size === 1) geste.current = { multi: false, deplace: false };
    if (pointeurs.current.size === 2) {
      geste.current.multi = true;
      dernierTap.current = null;
      pincement.current = { distance: distance(), zoom: zoomCourant.current };
    }
  };
  const surMouvement = (e: EvenementPointeur<HTMLDivElement>) => {
    const p = pointeurs.current.get(e.pointerId);
    if (!p) return;
    if (Math.hypot(e.clientX - p.x, e.clientY - p.y) > DEPLACEMENT_APPUI_PX) {
      geste.current.deplace = true;
      dernierTap.current = null; // un glissement n'est pas un tap
    }
    if (pointeurs.current.size < 2) return;
    pointeurs.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const depart = pincement.current;
    if (depart && depart.distance > 0) changer((depart.zoom * distance()) / depart.distance);
  };
  const surLevee = (e: EvenementPointeur<HTMLDivElement>) => {
    const seul = pointeurs.current.size === 1 && pointeurs.current.has(e.pointerId);
    pointeurs.current.delete(e.pointerId);
    if (pointeurs.current.size < 2) pincement.current = null;
    const etaitMulti = geste.current.multi;
    if (pointeurs.current.size === 0 && etaitMulti) finDeGeste();
    if (!seul || etaitMulti || geste.current.deplace) return;
    // Double tap : de 100 % à 200 %, sinon retour à 100 %.
    const t = e.timeStamp;
    const avant = dernierTap.current;
    if (avant && t - avant.t <= DELAI_DOUBLE_TAP_MS && Math.hypot(e.clientX - avant.x, e.clientY - avant.y) <= DISTANCE_DOUBLE_TAP_PX) {
      dernierTap.current = null;
      changer(zoomCourant.current > ZOOM_MIN + TOLERANCE_ZOOM ? ZOOM_MIN : 200);
    } else {
      dernierTap.current = { t, x: e.clientX, y: e.clientY };
    }
  };
  // Annulation ou perte de la capture d'un pointeur encore suivi : il est purgé (la capture se perd aussi après
  // une levée normale, déjà traitée : sans effet alors).
  const surAbandon = (e: EvenementPointeur<HTMLDivElement>) => {
    if (!pointeurs.current.delete(e.pointerId)) return;
    if (pointeurs.current.size < 2) pincement.current = null;
    dernierTap.current = null;
    if (pointeurs.current.size === 0) finDeGeste();
  };

  return (
    <div data-testid="image-agrandie" onKeyDown={surTouche} className="flex min-h-0 flex-1 flex-col gap-2 px-4 py-3">
      <div className="flex shrink-0 items-center gap-1">
        <button
          type="button"
          ref={boutonRetour}
          data-testid="retour-image"
          onClick={surRetour}
          className={cn(BOUTON, "min-h-touch px-3")}
        >
          <ArrowLeft aria-hidden="true" className="size-4 [stroke-width:1.75]" />
          {TEXTES_SOURCES.retourImage}
        </button>
        <span className="flex-1" />
        <BoutonZoom
          libelle={TEXTES_SOURCES.zoomArriere}
          icone={Minus}
          inactif={zoom <= ZOOM_MIN + TOLERANCE_ZOOM}
          surClic={() => changer(palierPrecedent(zoomCourant.current))}
        />
        <BoutonZoom
          libelle={TEXTES_SOURCES.zoomAvant}
          icone={Plus}
          inactif={zoom >= ZOOM_MAX - TOLERANCE_ZOOM}
          surClic={() => changer(palierSuivant(zoomCourant.current))}
        />
        <BoutonZoom
          libelle={TEXTES_SOURCES.reinitialiserZoom}
          icone={RotateCcw}
          inactif={zoom <= ZOOM_MIN + TOLERANCE_ZOOM}
          surClic={() => changer(ZOOM_MIN)}
        />
      </div>
      {/* Annonce discrète du niveau de zoom. */}
      <p role="status" data-testid="niveau-zoom" className="sr-only">
        {annonce}
      </p>
      <div
        ref={zoneDefilement}
        role="region"
        aria-label={TEXTES_SOURCES.imageAgrandie}
        tabIndex={0}
        data-testid="zone-image"
        onPointerDown={surAppui}
        onPointerMove={surMouvement}
        onPointerUp={surLevee}
        onPointerCancel={surAbandon}
        onLostPointerCapture={surAbandon}
        className="min-h-0 flex-1 touch-pan-x touch-pan-y overflow-auto overscroll-contain rounded-md border border-border bg-surface outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
      >
        {/* eslint-disable-next-line @next/next/no-img-element -- URL d'objet locale */}
        <img
          ref={image}
          src={url}
          alt={alt}
          draggable={false}
          data-testid="image-page-agrandie"
          className="block h-auto w-full max-w-none select-none"
        />
      </div>
    </div>
  );
}
