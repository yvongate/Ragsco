import { readFileSync } from "node:fs";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const deconnecter = vi.fn();
let chemin = "/accueil";
vi.mock("next/navigation", () => ({ usePathname: () => chemin }));
const listerSessions = vi.fn();
vi.mock("@/lib/sessions/api", () => ({ listerSessions: (...a: unknown[]) => listerSessions(...a) }));
vi.mock("@/lib/auth/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/auth/session")>()),
  deconnecter: () => deconnecter(),
}));

import { reinitialiserListe } from "@/lib/sessions/liste";
import { simulerSysteme } from "@/lib/theme/test-utils";
import { Coquille } from "./coquille";
import { initiales, libelleProfil } from "./profil";

const ETUDIANT = {
  id: "u",
  email: "awa.diallo@example.invalid",
  nom: "Awa Diallo",
  actif: true,
  role: "etudiant" as const,
  mode_affichage: "systeme" as const,
  information_vue: true,
};
const ADMIN = { ...ETUDIANT, nom: null, email: "admin@example.invalid", role: "administrateur" as const };

let systeme: ReturnType<typeof simulerSysteme>;
beforeEach(() => {
  systeme = simulerSysteme(false);
  reinitialiserListe();
  listerSessions.mockResolvedValue({ items: [], next_cursor: null });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  chemin = "/accueil";
  vi.clearAllMocks();
});

const barre = () => screen.getByTestId("barre-laterale");
const ouvrirTiroir = () => fireEvent.click(screen.getByRole("button", { name: "Ouvrir le menu" }));

describe("Coquille : barre latérale", () => {
  it("Étudiant : « Nouvelle session », état vide, profil en pied, contenu", async () => {
    render(
      <Coquille profil={ETUDIANT}>
        <h1>Page</h1>
      </Coquille>,
    );
    const lien = within(barre()).getByRole("link", { name: "Nouvelle session" });
    expect(lien.getAttribute("href")).toBe("/accueil");
    expect(await within(barre()).findByText("Vos sessions apparaîtront ici.")).toBeTruthy();
    expect(within(barre()).queryByRole("link", { name: "Tableau de bord" })).toBeNull();
    expect(within(barre()).getByText("Ragsco")).toBeTruthy();
    expect(within(barre()).getByText("Awa Diallo")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Page" })).toBeTruthy();
  });

  it("Administrateur : « Tableau de bord », « Documents », « Étudiants » et « Statistiques », aucune session ni nouvelle session", () => {
    chemin = "/admin";
    render(<Coquille profil={ADMIN} />);
    const lien = within(barre()).getByRole("link", { name: "Tableau de bord" });
    expect(lien.getAttribute("href")).toBe("/admin");
    expect(lien.getAttribute("aria-current")).toBe("page");
    expect(within(barre()).getAllByRole("link").map((l) => l.textContent)).toEqual(["Tableau de bord", "Documents", "Étudiants", "Statistiques"]);
    expect(screen.queryByText("Vos sessions apparaîtront ici.")).toBeNull();
    expect(screen.queryByRole("link", { name: "Nouvelle session" })).toBeNull();
    // Sans nom : l'adresse e-mail est affichée.
    expect(within(barre()).getByText("admin@example.invalid")).toBeTruthy();
  });

  it("Administrateur : « Étudiants » pointe vers /admin/etudiants, courante sur la page et ses sous-chemins seulement (story 6.2)", () => {
    chemin = "/admin/etudiants";
    const { unmount } = render(<Coquille profil={ADMIN} />);
    const etudiants = within(barre()).getByRole("link", { name: "Étudiants" });
    expect(etudiants.getAttribute("href")).toBe("/admin/etudiants");
    expect(etudiants.getAttribute("aria-current")).toBe("page");
    expect(within(barre()).getByRole("link", { name: "Documents" }).hasAttribute("aria-current")).toBe(false);
    unmount();
    chemin = "/admin/documents";
    render(<Coquille profil={ADMIN} />);
    expect(within(barre()).getByRole("link", { name: "Étudiants" }).hasAttribute("aria-current")).toBe(false);
  });

  it("Administrateur : « Documents » présente, marquée courante sur /admin/documents", () => {
    chemin = "/admin/documents";
    render(<Coquille profil={ADMIN} />);
    const documents = within(barre()).getByRole("link", { name: "Documents" });
    expect(documents.getAttribute("href")).toBe("/admin/documents");
    expect(documents.getAttribute("aria-current")).toBe("page");
    expect(within(barre()).getByRole("link", { name: "Tableau de bord" }).hasAttribute("aria-current")).toBe(false);
    expect(screen.getByRole("main").className).toContain("max-w-[1120px]");
  });

  it("Administrateur : sous-chemin /admin/documents/<id> courant et large ; /admin/documentsX non", () => {
    chemin = "/admin/documents/abc";
    const { unmount } = render(<Coquille profil={ADMIN} />);
    expect(within(barre()).getByRole("link", { name: "Documents" }).getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("main").className).toContain("max-w-[1120px]");
    unmount();
    chemin = "/admin/documentsX";
    render(<Coquille profil={ADMIN} />);
    expect(within(barre()).getByRole("link", { name: "Documents" }).hasAttribute("aria-current")).toBe(false);
    expect(screen.getByRole("main").className).toContain("max-w-reading");
  });

  it("Administrateur : « Documents » non courante ailleurs, lecture à 720 px (Étudiants ; adapté à la story 6.4 : /admin est large)", () => {
    chemin = "/admin/etudiants";
    render(<Coquille profil={ADMIN} />);
    expect(within(barre()).getByRole("link", { name: "Documents" }).hasAttribute("aria-current")).toBe(false);
    expect(screen.getByRole("main").className).toContain("max-w-reading");
  });

  it("Administrateur : le tableau de bord et les statistiques ont le contenu élargi (graphiques), pas /admin/statistiquesX (story 6.4 et 6.6)", () => {
    for (const [c, large] of [["/admin", true], ["/admin/statistiques", true], ["/admin/statistiquesX", false]] as const) {
      chemin = c;
      const { unmount } = render(<Coquille profil={ADMIN} />);
      expect(screen.getByRole("main").className).toContain(large ? "max-w-[1120px]" : "max-w-reading");
      unmount();
    }
  });

  it("Administrateur : « Statistiques » pointe vers /admin/statistiques, courante sur la page seulement (story 6.6)", () => {
    chemin = "/admin/statistiques";
    const { unmount } = render(<Coquille profil={ADMIN} />);
    const lien = within(barre()).getByRole("link", { name: "Statistiques" });
    expect(lien.getAttribute("href")).toBe("/admin/statistiques");
    expect(lien.getAttribute("aria-current")).toBe("page");
    expect(within(barre()).getByRole("link", { name: "Tableau de bord" }).hasAttribute("aria-current")).toBe(false);
    unmount();
    chemin = "/admin";
    render(<Coquille profil={ADMIN} />);
    expect(within(barre()).getByRole("link", { name: "Statistiques" }).hasAttribute("aria-current")).toBe(false);
  });

  it("chargement : squelettes à la place du profil et du contenu, jamais de spinner", () => {
    render(
      <Coquille profil={null} chargement>
        <h1>Page</h1>
      </Coquille>,
    );
    expect(within(barre()).getByRole("status", { name: "Chargement du profil" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Page" })).toBeNull();
    expect(screen.getByRole("main").getAttribute("aria-busy")).toBe("true");
    // Rôle inconnu avant la réponse de /me : aucune navigation.
    expect(within(barre()).queryByRole("link")).toBeNull();
  });

  it("page commune sans profil : navigation en squelettes jusqu'au rôle", () => {
    const { rerender } = render(<Coquille profil={null} chargement />);
    expect(within(barre()).queryByRole("link")).toBeNull();
    rerender(<Coquille profil={ADMIN} />);
    expect(within(barre()).getByRole("link", { name: "Tableau de bord" })).toBeTruthy();
  });

  it("initiales et libellé du profil", () => {
    expect(initiales(ETUDIANT)).toBe("AD");
    expect(initiales({ nom: "Awa", email: "x@y.z" })).toBe("AW");
    expect(initiales({ nom: null, email: "karim@example.invalid" })).toBe("KA");
    expect(libelleProfil({ nom: "  ", email: "a@b.c" })).toBe("a@b.c");
  });
});

describe("Coquille : contrôles de largeur", () => {
  it("barre persistante à partir de 821 px, en-tête et tiroir à 820 px et moins", () => {
    render(<Coquille profil={ETUDIANT} />);
    const classesBarre = barre().className;
    expect(classesBarre).toContain("hidden");
    expect(classesBarre).toContain("min-[821px]:block");
    expect(screen.getByTestId("entete-mobile").className).toContain("min-[821px]:hidden");
    ouvrirTiroir();
    expect(screen.getByTestId("tiroir").className).toContain("min-[821px]:hidden");
    const panneau = screen.getByRole("dialog");
    expect(panneau.className).toContain("w-[85%]");
    expect(panneau.className).toContain("max-w-sidebar-width");
    // Un seul point de rupture : 821 px (820 px inclus côté mobile).
    expect(document.body.innerHTML).not.toMatch(/min-\[820px\]|max-\[821px\]/);
  });

  it("colonne de lecture de 720 px, barre de 280 px, zone sûre et mouvement réduit respectés", () => {
    render(<Coquille profil={ETUDIANT} />);
    expect(screen.getByRole("main").className).toContain("max-w-reading");
    expect(screen.getByRole("main").className).toContain("env(safe-area-inset-bottom)");
    const css = readFileSync("src/app/globals.css", "utf8");
    expect(css).toMatch(/--sidebar-width:\s*280px/);
    expect(css).toMatch(/--reading-width:\s*720px/);
    expect(css).toMatch(/--touch-target:\s*44px/);
    expect(css).toMatch(/--spacing-reading:\s*var\(--reading-width\)/);
    expect(css).toMatch(/--spacing-sidebar-width:\s*var\(--sidebar-width\)/);
    expect(css).toContain("prefers-reduced-motion: reduce");
    expect(css).toMatch(/tiroir-entree 200ms/);
  });

  it("en-tête mobile : bouton menu de 44 px, titre, « Nouvelle session » pour l'Étudiant seulement", () => {
    const { rerender } = render(<Coquille profil={ETUDIANT} />);
    const entete = screen.getByTestId("entete-mobile");
    expect(screen.getByRole("button", { name: "Ouvrir le menu" }).className).toContain("size-touch");
    expect(within(entete).getByText("Ragsco")).toBeTruthy();
    expect(within(entete).getByRole("link", { name: "Nouvelle session" })).toBeTruthy();
    rerender(<Coquille profil={ADMIN} />);
    expect(within(screen.getByTestId("entete-mobile")).queryByRole("link")).toBeNull();
  });
});

describe("Coquille : tiroir", () => {
  const rendre = () => render(<Coquille profil={ETUDIANT} />);

  it("fermé par défaut ; s'ouvre avec le focus dans le tiroir", () => {
    rendre();
    expect(screen.queryByRole("dialog")).toBeNull();
    const bouton = screen.getByRole("button", { name: "Ouvrir le menu" });
    expect(bouton.getAttribute("aria-expanded")).toBe("false");
    ouvrirTiroir();
    const dialogue = screen.getByRole("dialog", { name: "Menu" });
    expect(dialogue.getAttribute("aria-modal")).toBe("true");
    expect(bouton.getAttribute("aria-expanded")).toBe("true");
    expect(dialogue.contains(document.activeElement)).toBe(true);
    expect(screen.getByTestId("voile")).toBeTruthy();
  });

  it("Échap ferme et rend le focus au bouton menu", () => {
    rendre();
    ouvrirTiroir();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Ouvrir le menu" }));
  });

  it("le voile ferme et rend le focus au bouton menu", () => {
    rendre();
    ouvrirTiroir();
    fireEvent.click(screen.getByTestId("voile"));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Ouvrir le menu" }));
  });

  it("le bouton de fermeture ferme et rend le focus", () => {
    rendre();
    ouvrirTiroir();
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Fermer le menu" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Ouvrir le menu" }));
  });

  it("le choix d'une entrée ferme le tiroir", () => {
    rendre();
    ouvrirTiroir();
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("link", { name: "Nouvelle session" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Ouvrir le menu" }));
  });

  it("piège le focus : Tab sur le dernier élément revient au premier, Maj+Tab inversement", () => {
    rendre();
    ouvrirTiroir();
    const dialogue = screen.getByRole("dialog");
    const focalisables = Array.from(dialogue.querySelectorAll<HTMLElement>("a[href],button:not([disabled])"));
    const premier = focalisables[0];
    const dernier = focalisables[focalisables.length - 1];
    expect(document.activeElement).toBe(premier);
    dernier.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toBe(premier);
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(dernier);
    // Focus sorti du tiroir : ramené dedans.
    screen.getByRole("button", { name: "Ouvrir le menu" }).focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(dialogue.contains(document.activeElement)).toBe(true);
  });
});

describe("Coquille : tiroir ouvert, arrière-plan et largeur", () => {
  const rendre = () => render(<Coquille profil={ETUDIANT}><h1>Page</h1></Coquille>);

  it("arrière-plan inerte et défilement verrouillé tant que le tiroir est ouvert, rétablis ensuite", () => {
    rendre();
    expect(barre().hasAttribute("inert")).toBe(false);
    expect(document.body.classList.contains("overflow-hidden")).toBe(false);
    ouvrirTiroir();
    expect(barre().hasAttribute("inert")).toBe(true);
    expect(screen.getByRole("main").closest("[inert]")).toBeTruthy();
    expect(document.body.classList.contains("overflow-hidden")).toBe(true);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(barre().hasAttribute("inert")).toBe(false);
    expect(screen.getByRole("main").closest("[inert]")).toBeNull();
    expect(document.body.classList.contains("overflow-hidden")).toBe(false);
  });

  it("passage de 820 à 821 px tiroir ouvert : tiroir fermé, focus sur le contenu principal", () => {
    rendre();
    ouvrirTiroir();
    act(() => systeme.elargir(true));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("main"));
    expect(document.body.classList.contains("overflow-hidden")).toBe(false);
    // Le drapeau de saut ne persiste pas : la fermeture suivante rend le focus au bouton menu.
    ouvrirTiroir();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Ouvrir le menu" }));
  });

  it("un passage à 820 px et moins ne ferme pas le tiroir", () => {
    rendre();
    ouvrirTiroir();
    act(() => systeme.elargir(false));
    expect(screen.getByRole("dialog")).toBeTruthy();
  });
});

describe("Menu du profil", () => {
  const rendre = () => render(<Coquille profil={ETUDIANT} />);
  const declencheur = () => within(barre()).getByRole("button", { name: /Menu du profil/ });

  it("s'ouvre avec « Paramètres » et « Se déconnecter » (44 px)", () => {
    rendre();
    expect(declencheur().getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(declencheur());
    const menu = screen.getByRole("menu", { name: "Menu du profil" });
    const entrees = within(menu).getAllByRole("menuitem");
    expect(entrees.map((e) => e.textContent)).toEqual(["Paramètres", "Se déconnecter"]);
    expect(within(menu).getByRole("menuitem", { name: "Paramètres" }).getAttribute("href")).toBe("/parametres");
    for (const e of entrees) expect(e.className).toContain("min-h-touch");
    expect(document.activeElement).toBe(entrees[0]);
  });

  it("flèches : parcourent les entrées en boucle", () => {
    rendre();
    fireEvent.click(declencheur());
    const [a, b] = within(screen.getByRole("menu")).getAllByRole("menuitem");
    fireEvent.keyDown(a, { key: "ArrowDown" });
    expect(document.activeElement).toBe(b);
    fireEvent.keyDown(b, { key: "ArrowDown" });
    expect(document.activeElement).toBe(a);
    fireEvent.keyDown(a, { key: "ArrowUp" });
    expect(document.activeElement).toBe(b);
  });

  it("depuis le déclencheur : bas va à la première entrée, haut à la dernière ; Début et Fin", () => {
    rendre();
    fireEvent.click(declencheur());
    const [a, b] = within(screen.getByRole("menu")).getAllByRole("menuitem");
    declencheur().focus();
    fireEvent.keyDown(declencheur(), { key: "ArrowUp" });
    expect(document.activeElement).toBe(b);
    declencheur().focus();
    fireEvent.keyDown(declencheur(), { key: "ArrowDown" });
    expect(document.activeElement).toBe(a);
    fireEvent.keyDown(a, { key: "End" });
    expect(document.activeElement).toBe(b);
    fireEvent.keyDown(b, { key: "Home" });
    expect(document.activeElement).toBe(a);
  });

  it("Tab ferme le menu et rend le focus au déclencheur", () => {
    rendre();
    fireEvent.click(declencheur());
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: "Tab" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(declencheur());
  });

  it("Échap ferme et rend le focus au déclencheur", () => {
    rendre();
    fireEvent.click(declencheur());
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(declencheur());
  });

  it("« Se déconnecter » applique la déconnexion de la story 1.6, une seule fois", () => {
    deconnecter.mockResolvedValue(undefined);
    rendre();
    fireEvent.click(declencheur());
    fireEvent.click(screen.getByRole("menuitem", { name: "Se déconnecter" }));
    expect(deconnecter).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("menuitem", { name: "Se déconnecter" }));
    expect(deconnecter).toHaveBeenCalledTimes(1);
  });

  it("dans le tiroir : Échap ferme le menu d'abord, le tiroir ensuite", () => {
    rendre();
    ouvrirTiroir();
    const dialogue = screen.getByRole("dialog");
    fireEvent.click(within(dialogue).getByRole("button", { name: /Menu du profil/ }));
    expect(screen.getByRole("menu")).toBeTruthy();
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: "Escape" });
    expect(screen.queryByRole("menu")).toBeNull();
    expect(screen.getByRole("dialog")).toBeTruthy();
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("« Paramètres » ferme le tiroir", () => {
    rendre();
    ouvrirTiroir();
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: /Menu du profil/ }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Paramètres" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
