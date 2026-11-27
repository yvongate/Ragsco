"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { ChartColumn, FileText, LayoutDashboard, Menu, Plus, Users, X, type LucideIcon } from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import { Toast } from "@/components/documents/toast";
import type { Profil, Role } from "@/lib/auth/session";
import { TEXTES_COQUILLE } from "@/lib/messages";
import { abonnerListe, lireEtatListe } from "@/lib/sessions/liste";
import { titreVisible } from "@/lib/sessions/titre";
import { abonnerRecherche, lireEtatRecherche } from "@/lib/sessions/recherche";
import { cn } from "@/lib/utils";
import { usePiegeFocus } from "./focus";
import { ATTRIBUT_CHAMP_RECHERCHE } from "./champ-recherche";
import { ListeSessions, sessionOuverte } from "./liste-sessions";
import { MenuProfil } from "./menu-profil";

function Squelette({ className }: { className?: string }) {
  return <div aria-hidden="true" className={cn("pulse-lent rounded-md bg-border", className)} />;
}

const LIEN_NAV =
  "relative flex min-h-touch items-center gap-3 rounded-md px-3 body text-ink outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring";

function EntreeAdmin({
  href,
  libelle,
  icone: Icone,
  actif,
  onNavigate,
}: {
  href: string;
  libelle: string;
  icone: LucideIcon;
  actif: boolean;
  onNavigate?: () => void;
}) {
  return (
    <Link
      href={href}
      aria-current={actif ? "page" : undefined}
      onClick={onNavigate}
      className={cn(
        LIEN_NAV,
        actif && "bg-accent-soft before:absolute before:inset-y-2 before:left-0 before:w-0.5 before:bg-accent-vis",
      )}
    >
      <Icone aria-hidden="true" className="size-4 shrink-0 text-ink-muted" />
      {libelle}
    </Link>
  );
}

/** Écran Documents : `/admin/documents` ou un sous-chemin (jamais `/admin/documentsX`). */
function estDocuments(chemin: string): boolean {
  return chemin === "/admin/documents" || chemin.startsWith("/admin/documents/");
}

/** Écran Étudiants : `/admin/etudiants` ou un sous-chemin. */
function estEtudiants(chemin: string): boolean {
  return chemin === "/admin/etudiants" || chemin.startsWith("/admin/etudiants/");
}

/** Écran Statistiques : `/admin/statistiques` ou un sous-chemin. */
function estStatistiques(chemin: string): boolean {
  return chemin === "/admin/statistiques" || chemin.startsWith("/admin/statistiques/");
}

function NavigationAdmin({ onNavigate }: { onNavigate?: () => void }) {
  const chemin = usePathname() ?? "";
  return (
    <div className="flex flex-col gap-1">
      <EntreeAdmin
        href="/admin"
        libelle={TEXTES_COQUILLE.tableauDeBord}
        icone={LayoutDashboard}
        actif={chemin === "/admin"}
        onNavigate={onNavigate}
      />
      <EntreeAdmin
        href="/admin/documents"
        libelle={TEXTES_COQUILLE.documents}
        icone={FileText}
        actif={estDocuments(chemin)}
        onNavigate={onNavigate}
      />
      <EntreeAdmin
        href="/admin/etudiants"
        libelle={TEXTES_COQUILLE.etudiants}
        icone={Users}
        actif={estEtudiants(chemin)}
        onNavigate={onNavigate}
      />
      <EntreeAdmin
        href="/admin/statistiques"
        libelle={TEXTES_COQUILLE.statistiques}
        icone={ChartColumn}
        actif={estStatistiques(chemin)}
        onNavigate={onNavigate}
      />
    </div>
  );
}

function BoutonNouvelleSession({ onNavigate, className }: { onNavigate?: () => void; className?: string }) {
  return (
    <Link href="/accueil" data-nouvelle-session="" onClick={onNavigate} className={cn(buttonVariants({ variant: "primary" }), className)}>
      <Plus aria-hidden="true" />
      {TEXTES_COQUILLE.nouvelleSession}
    </Link>
  );
}

// Contenu commun à la barre latérale (821 px et plus) et au tiroir (820 px et moins).
function ContenuBarre({
  role,
  profil,
  onNavigate,
  onChoisirSession,
  onFermer,
  surAcces,
}: {
  role: Role | null;
  profil: Profil | null;
  onNavigate?: () => void;
  onChoisirSession?: () => void;
  onFermer?: () => void;
  surAcces?: (e: unknown) => void;
}) {
  return (
    <div className="flex h-full flex-col">
      <div className="flex h-14 shrink-0 items-center gap-3 pl-4 pr-2">
        <span aria-hidden="true" className="size-7 shrink-0 rounded-md bg-accent" />
        <span className="title flex-1 text-ink">{TEXTES_COQUILLE.marque}</span>
        {onFermer && (
          <button
            type="button"
            aria-label={TEXTES_COQUILLE.fermerMenu}
            onClick={onFermer}
            className="flex size-touch shrink-0 items-center justify-center rounded-md text-ink-muted outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
          >
            <X aria-hidden="true" className="size-5" />
          </button>
        )}
      </div>
      <nav aria-label={TEXTES_COQUILLE.navigation} className="min-h-0 flex-1 overflow-y-auto px-3 py-2">
        {role === "etudiant" && (
          <div className="flex flex-col gap-4">
            <BoutonNouvelleSession onNavigate={onNavigate} className="w-full" />
            {profil && <ListeSessions proprietaire={profil.id} surAcces={surAcces} onChoisir={onChoisirSession} />}
          </div>
        )}
        {role === "administrateur" && <NavigationAdmin onNavigate={onNavigate} />}
        {role === null && (
          <div className="flex flex-col gap-3" aria-hidden="true">
            <Squelette className="h-11" />
            <Squelette className="h-4 w-2/3" />
          </div>
        )}
      </nav>
      <div className="border-t border-border p-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
        {profil ? (
          <MenuProfil profil={profil} onNavigate={onNavigate} />
        ) : (
          <div role="status" aria-label={TEXTES_COQUILLE.chargement} className="flex min-h-touch items-center gap-3 px-2">
            <Squelette className="size-8 shrink-0 rounded-full" />
            <Squelette className="h-4 flex-1" />
          </div>
        )}
      </div>
    </div>
  );
}

function SqueletteContenu() {
  return (
    <div aria-hidden="true" className="flex flex-col gap-4">
      <Squelette className="h-8 w-2/3" />
      <Squelette className="h-4 w-full" />
      <Squelette className="h-4 w-5/6" />
    </div>
  );
}

// Coquille de l'application, partagée par l'Étudiant et l'Administrateur : barre latérale de 280 px à
// partir de 821 px, tiroir de 85 % (280 px au plus) à 820 px et moins. Nom, rôle et navigation ne
// viennent que du profil reçu : `profil` null = chargement, squelettes neutres, jamais de spinner
// plein écran.
export function Coquille({
  profil,
  chargement = false,
  surAcces,
  children,
}: {
  profil: Profil | null;
  chargement?: boolean;
  /** Refus `403` de la liste des sessions : la garde affiche les écrans des stories 1.5/1.6. */
  surAcces?: (e: unknown) => void;
  children?: ReactNode;
}) {
  const role: Role | null = profil?.role ?? null;
  // Écran Documents : contenu élargi (1 120 px au plus) pour le tableau ; lecture à 720 px ailleurs.
  const chemin = usePathname() ?? "";
  const large = estDocuments(chemin) || chemin === "/admin" || estStatistiques(chemin); // tableau de bord et statistiques : graphiques
  // Titre de la session ouverte dans l'en-tête mobile (story 4.5) : suit le renommage ; la marque sinon.
  const liste = useSyncExternalStore(abonnerListe, lireEtatListe, lireEtatListe);
  const recherche = useSyncExternalStore(abonnerRecherche, lireEtatRecherche, lireEtatRecherche);
  const ouverteId = role === "etudiant" ? sessionOuverte(chemin) : null;
  const sessionActive =
    ouverteId === null
      ? undefined
      : (liste.items.find((s) => s.id === ouverteId) ?? recherche.items?.find((s) => s.id === ouverteId));
  const titreEntete = titreVisible(sessionActive?.titre) ? sessionActive.titre : TEXTES_COQUILLE.marque;
  const [ouvert, setOuvert] = useState(false);
  const boutonMenu = useRef<HTMLButtonElement>(null);
  const tiroir = useRef<HTMLDivElement>(null);
  const principal = useRef<HTMLElement>(null);
  const sauterRetour = useRef(false);
  const fermer = useCallback(() => setOuvert(false), []);
  // Session choisie dans le tiroir : il se ferme et le focus passe au contenu (UX-DR21), pas au bouton menu.
  const choisirSession = useCallback(() => {
    sauterRetour.current = true;
    setOuvert(false);
    principal.current?.focus();
  }, []);
  usePiegeFocus(ouvert, tiroir, boutonMenu, fermer, sauterRetour);

  // Raccourcis desktop facultatifs (story 4.6) : Ctrl/Cmd+K place le focus dans le champ de recherche (et ouvre le tiroir
  // sur mobile), Ctrl/Cmd+Maj+O ouvre l'Accueil. `preventDefault` seulement quand la combinaison est traitée ; ni l'une
  // ni l'autre ne s'active pendant une saisie dans un dialogue (hors tiroir) et Maj+O jamais pendant une saisie de texte.
  const focusRechercheApres = useRef(false);
  const focaliserRecherche = useCallback((zone: ParentNode) => {
    const champ = Array.from(zone.querySelectorAll<HTMLElement>(`[${ATTRIBUT_CHAMP_RECHERCHE}]`)).find(
      (el) => !el.closest("[inert]"),
    );
    champ?.focus();
    return champ !== undefined;
  }, []);
  useEffect(() => {
    if (role !== "etudiant") return;
    const surTouche = (e: globalThis.KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing || e.repeat || e.altKey || !(e.ctrlKey || e.metaKey)) return;
      const touche = e.key.toLowerCase();
      if (touche !== "k" && touche !== "o") return;
      if (touche === "k" && e.shiftKey) return;
      if (touche === "o" && !e.shiftKey) return;
      const cible = e.target instanceof HTMLElement ? e.target : null;
      const dialogue = cible?.closest('[role="dialog"]') ?? null;
      if (dialogue !== null && dialogue !== tiroir.current) return; // saisie dans un dialogue : jamais détournée
      if (touche === "o") {
        const saisie = cible !== null && (cible.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(cible.tagName));
        if (saisie) return; // compositeur, champs : Ctrl/Cmd+Maj+O n'est pas pris
        const lien = Array.from(document.querySelectorAll<HTMLElement>("a[data-nouvelle-session]")).find(
          (el) => !el.closest("[inert]"),
        );
        if (!lien) return;
        e.preventDefault();
        lien.click();
        return;
      }
      const bureau = typeof window.matchMedia !== "function" || window.matchMedia("(min-width: 821px)").matches;
      e.preventDefault();
      if (bureau) focaliserRecherche(document);
      else if (ouvert) focaliserRecherche(tiroir.current ?? document);
      else {
        focusRechercheApres.current = true;
        setOuvert(true);
      }
    };
    document.addEventListener("keydown", surTouche);
    return () => document.removeEventListener("keydown", surTouche);
  }, [role, ouvert, focaliserRecherche]);
  // Tiroir ouvert par le raccourci : le focus va au champ (après le piège de focus, qui place d'abord le premier élément).
  useEffect(() => {
    if (!ouvert || !focusRechercheApres.current) return;
    focusRechercheApres.current = false;
    focaliserRecherche(tiroir.current ?? document);
  }, [ouvert, focaliserRecherche]);

  // Défilement de la page verrouillé tant que le tiroir est ouvert, rétabli à la fermeture.
  useEffect(() => {
    if (!ouvert) return;
    const corps = document.body;
    if (corps.classList.contains("overflow-hidden")) return;
    corps.classList.add("overflow-hidden");
    return () => corps.classList.remove("overflow-hidden");
  }, [ouvert]);

  // Passage à la barre persistante (rotation, redimensionnement) : le tiroir se ferme.
  useEffect(() => {
    if (!ouvert) return;
    if (typeof window.matchMedia !== "function") return;
    const requete = window.matchMedia("(min-width: 821px)");
    const surChangement = () => {
      if (!requete.matches) return;
      // Le bouton menu disparaît : le focus passe au contenu principal.
      sauterRetour.current = true;
      setOuvert(false);
      principal.current?.focus();
    };
    requete.addEventListener("change", surChangement);
    return () => requete.removeEventListener("change", surChangement);
  }, [ouvert]);

  return (
    <div className="min-h-dvh bg-bg text-ink min-[821px]:grid min-[821px]:grid-cols-[var(--sidebar-width)_minmax(0,1fr)]">
      <aside
        inert={ouvert}
        data-testid="barre-laterale"
        className="sticky top-0 hidden h-dvh border-r border-sidebar-border bg-sidebar min-[821px]:block"
      >
        <ContenuBarre role={role} profil={profil} surAcces={surAcces} />
      </aside>

      <div inert={ouvert} className="pousse-par-panneau flex min-h-dvh min-w-0 flex-col">
        <header
          data-testid="entete-mobile"
          className="sticky top-0 z-30 flex h-14 shrink-0 items-center gap-2 border-b border-border bg-bg px-2 min-[821px]:hidden"
        >
          <button
            ref={boutonMenu}
            type="button"
            aria-label={TEXTES_COQUILLE.ouvrirMenu}
            aria-expanded={ouvert}
            aria-haspopup="dialog"
            onClick={() => setOuvert(true)}
            className="flex size-touch shrink-0 items-center justify-center rounded-md text-ink outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
          >
            <Menu aria-hidden="true" className="size-5" />
          </button>
          <span className="title min-w-0 flex-1 truncate text-ink">{titreEntete}</span>
          {role === "etudiant" && <BoutonNouvelleSession className="shrink-0" />}
        </header>

        <main
          ref={principal}
          tabIndex={-1}
          aria-busy={chargement || undefined}
          className={cn(
            "mx-auto w-full flex-1 outline-none px-4 py-6 pb-[max(1.5rem,env(safe-area-inset-bottom))] min-[821px]:px-6",
            large ? "max-w-[1120px]" : "max-w-reading",
          )}
        >
          {chargement ? <SqueletteContenu /> : children}
        </main>
      </div>

      {ouvert && (
        <div data-testid="tiroir" className="fixed inset-0 z-40 min-[821px]:hidden">
          <div
            data-testid="voile"
            aria-hidden="true"
            onClick={fermer}
            className="anim-voile absolute inset-0 bg-scrim"
          />
          <div
            ref={tiroir}
            role="dialog"
            aria-modal="true"
            aria-label={TEXTES_COQUILLE.menuTitre}
            className="anim-tiroir elev-2 absolute inset-y-0 left-0 w-[85%] max-w-sidebar-width bg-sidebar"
          >
            <ContenuBarre
              role={role}
              profil={profil}
              onNavigate={fermer}
              onChoisirSession={choisirSession}
              onFermer={fermer}
              surAcces={surAcces}
            />
          </div>
        </div>
      )}
      <Toast message={liste.annonce?.message ?? null} identifiant={liste.annonce?.id ?? 0} />
    </div>
  );
}
