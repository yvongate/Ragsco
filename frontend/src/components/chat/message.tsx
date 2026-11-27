import type { ReactNode } from "react";
import { cn } from "@/lib/utils";
import { TEXTES_CONVERSATION } from "@/lib/messages";

// Message de la conversation : composant local, gardé après examen du composant `message` de shadcn.io
// (spec-rebranchement-shadcn.md). La question est une bulle à droite, en texte brut ; la Réponse n'a pas de
// bulle, occupe toute la colonne et porte l'avatar de marque de 24 px (monogramme décoratif, aucune
// marque graphique n'existe dans le projet). Le contenu d'une Réponse Markdown est rendu par
// `Reponse` (reponse.tsx), jamais comme HTML.
//
// Le message est `aria-live="off"` : ni son apparition ni ses fragments ne sont annoncés ; la zone des
// messages (`ZoneMessages`) annonce uniquement la fin de génération.

/** Avatar de marque de 24 px : décoratif, masqué aux lecteurs d'écran ; la lettre est un pseudo-élément (aucun texte dans le DOM). */
export function AvatarMarque() {
  return (
    <span
      aria-hidden="true"
      data-testid="avatar-marque"
      className="mt-1 inline-flex size-6 shrink-0 items-center justify-center rounded-full bg-accent-soft text-[12px] leading-none font-semibold text-accent-ink select-none before:content-['R']"
    />
  );
}

export function Message({
  role,
  children,
  animee = false,
  curseur = false,
  decritPar,
}: {
  role: "question" | "reponse";
  children: ReactNode;
  /** Identifiant d'une note rattachée à ce message (sujet sensible, story 5.5) : lue avec la Réponse par les lecteurs d'écran. */
  decritPar?: string;
  /** Apparition d'une Réponse en direct : fondu avec 6 px de translation (absent sous mouvement réduit). */
  animee?: boolean;
  /** Curseur discret en fin de texte pendant la génération. */
  curseur?: boolean;
}) {
  const question = role === "question";
  return (
    <article
      aria-label={question ? TEXTES_CONVERSATION.vousAvezDemande : TEXTES_CONVERSATION.reponseDeRagsco}
      aria-live="off"
      aria-describedby={decritPar}
      className={cn("flex", question ? "justify-end" : "justify-start gap-3", animee && "anim-reponse")}
    >
      {!question && <AvatarMarque />}
      <div
        data-curseur={curseur ? "" : undefined}
        className={cn(
          "min-w-0 max-w-full break-words",
          question
            ? "body max-w-[85%] rounded-lg bg-surface px-4 py-2 whitespace-pre-wrap text-ink"
            : "answer flex-1 text-ink",
          curseur && "curseur-ecriture",
        )}
      >
        {children}
      </div>
    </article>
  );
}
