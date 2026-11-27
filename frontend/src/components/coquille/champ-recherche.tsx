"use client";

import { useId, useRef, type KeyboardEvent } from "react";
import { Search, X } from "lucide-react";
import { echapIgnore } from "@/lib/couches";
import { TEXTES_LISTE_SESSIONS } from "@/lib/messages";
import { effacerRecherche, saisirRecherche } from "@/lib/sessions/recherche";

/** Attribut du champ : Ctrl/Cmd+K le retrouve (barre persistante ou tiroir, selon celui qui est visible). */
export const ATTRIBUT_CHAMP_RECHERCHE = "data-champ-recherche";

/**
 * Champ « Rechercher une session » (story 4.6) : région `search`, saisie de 16 px et 44 px de haut, bouton « Effacer la
 * recherche » quand le champ n'est pas vide, aide des raccourcis (infobulle décrivant le champ). Échap vide le champ, le
 * focus y reste. Le texte n'est stocké que dans l'état de la recherche (jamais dans le stockage du navigateur).
 */
export function ChampRecherche({ valeur }: { valeur: string }) {
  const champ = useRef<HTMLInputElement>(null);
  const idAide = useId();

  const surTouche = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key !== "Escape" || valeur === "" || echapIgnore(e.nativeEvent)) return;
    // Échap vide la recherche ; un champ déjà vide laisse l'événement aux couches (tiroir).
    e.preventDefault();
    e.stopPropagation();
    effacerRecherche();
    champ.current?.focus();
  };

  return (
    <div role="search" className="group/recherche relative">
      <div className="relative">
        <Search
          aria-hidden="true"
          className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-ink-muted"
        />
        <input
          ref={champ}
          {...{ [ATTRIBUT_CHAMP_RECHERCHE]: "" }}
          type="search"
          value={valeur}
          maxLength={100}
          autoComplete="off"
          spellCheck={false}
          aria-label={TEXTES_LISTE_SESSIONS.rechercheLabel}
          aria-describedby={idAide}
          placeholder={TEXTES_LISTE_SESSIONS.rechercheLabel}
          onChange={(e) => saisirRecherche(e.target.value, e.nativeEvent instanceof InputEvent && e.nativeEvent.isComposing)}
          onCompositionEnd={(e) => saisirRecherche(e.currentTarget.value)}
          onKeyDown={surTouche}
          className="body h-touch w-full rounded-md border border-border bg-bg pl-9 pr-11 text-ink outline-none placeholder:text-ink-muted focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring [&::-webkit-search-cancel-button]:hidden [&::-webkit-search-decoration]:hidden"
        />
        {valeur !== "" && (
          <button
            type="button"
            aria-label={TEXTES_LISTE_SESSIONS.effacerRecherche}
            onClick={() => {
              effacerRecherche();
              champ.current?.focus();
            }}
            className="absolute right-0 top-0 flex size-touch items-center justify-center rounded-md text-ink-muted outline-none hover:bg-surface focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus-ring"
          >
            <X aria-hidden="true" className="size-4" />
          </button>
        )}
      </div>
      <p
        id={idAide}
        role="tooltip"
        className="meta elev-2 pointer-events-none absolute inset-x-0 top-full z-50 mt-1 hidden rounded-md border border-border bg-surface-raised px-3 py-2 text-ink-muted group-focus-within/recherche:block group-hover/recherche:block"
      >
        {TEXTES_LISTE_SESSIONS.rechercheRaccourcis}
      </p>
    </div>
  );
}
