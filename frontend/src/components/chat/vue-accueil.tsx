"use client";

import { useRef, useState } from "react";
import { Composer, envoiReussi, type ErreurCompositeur, type SurEnvoyer } from "@/components/chat/composer";
import { DialoguePii } from "@/components/chat/dialogue-pii";
import { Suggestions } from "@/components/chat/suggestions";
import { MessageErreurEnvoi } from "@/components/chat/envoi-en-direct";
import { useBrouillon } from "@/components/chat/use-brouillon";
import { useEchecEnvoi } from "@/components/chat/use-envoi";
import { useLimiteEnvoi } from "@/components/chat/use-limite";
import { useDecalageClavier } from "@/components/chat/use-decalage-clavier";
import { useProfilEnCache } from "@/lib/auth/use-profil";
import { TEXTES_ACCUEIL, salutation } from "@/lib/messages";
import { cn } from "@/lib/utils";

/** Prénom : premier mot du nom du profil ; inconnu si le nom est absent. */
export function prenomDuProfil(nom: string | null | undefined): string | null {
  return nom?.trim().split(/\s+/)[0] || null;
}

export type PropsVueAccueil = {
  /**
   * Gestionnaire d'envoi, éventuellement asynchrone. Sans retour (cas de la story 3.3 : la page n'en
   * fournit pas, l'envoi est simulé) : succès. `false`, `{ ok: false }` ou promesse rejetée : échec,
   * la saisie et le brouillon sont conservés. La story 3.5 le remplace par la création de la
   * Session et l'appel à l'API.
   */
  surEnvoyer?: SurEnvoyer;
  /** Erreur du serveur à afficher (story 3.5) : `QUESTION_TROP_LONGUE`, saisie conservée. */
  erreur?: ErreurCompositeur;
  /** Échec de l'envoi avant toute navigation (création de la Session) : message du code, saisie conservée. */
  codeErreur?: string | null;
  /** Appelé quand l'Étudiant modifie sa saisie (efface l'erreur d'envoi côté parent). */
  surModification?: () => void;
};

// Accueil : salutation, titre, sous-titre, suggestions et compositeur. Sur grand écran, le
// compositeur est centré dans le flux puis ancré en bas après le premier envoi réussi ; sur mobile
// il est toujours ancré en bas (zone de sécurité, remontée par le clavier virtuel).
export function VueAccueil({ surEnvoyer, erreur = null, codeErreur = null, surModification }: PropsVueAccueil) {
  const profil = useProfilEnCache();
  const { texte, changer } = useBrouillon(null);
  const decalage = useDecalageClavier();
  // Limite par minute (story 5.3) : les suggestions sont suspendues comme le compositeur (bandeau et décompte dans le compositeur).
  const limite = useLimiteEnvoi();
  const [aEnvoye, setAEnvoye] = useState(false);
  const [enCours, setEnCours] = useState(false);
  const [focusCompositeur, setFocusCompositeur] = useState(0);
  const verrou = useRef(false);
  // Échec avant le flux alors que l'Accueil est encore à l'écran : la question revient dans le compositeur.
  const { codeEchec, effacerEchec } = useEchecEnvoi(null, texte, changer, enCours);
  const code = codeEchec ?? codeErreur;
  const surChangement = (valeur: string) => {
    effacerEchec();
    surModification?.();
    changer(valeur);
  };

  // Un seul envoi à la fois, suggestions et compositeur confondus. Le compositeur vide lui-même
  // son champ en cas de succès ; une suggestion n'y touche jamais (le brouillon est conservé).
  const envoyer = async (question: string): Promise<boolean> => {
    if (verrou.current || limite.restant !== null) return false;
    verrou.current = true;
    setEnCours(true);
    try {
      const ok = await envoiReussi(() => surEnvoyer?.(question));
      if (ok) setAEnvoye(true);
      return ok;
    } finally {
      verrou.current = false;
      setEnCours(false);
    }
  };

  return (
    <div
      data-testid="vue-accueil"
      data-compositeur={aEnvoye ? "ancre" : "centre"}
      className={cn(
        "flex min-h-[calc(100dvh-6.5rem)] flex-col min-[821px]:min-h-[calc(100dvh-3rem)]",
        !aEnvoye && "min-[821px]:justify-center",
      )}
    >
      <div className="flex flex-col gap-6 pb-6">
        <header className="flex flex-col gap-2">
          <p className="title min-w-0 break-words text-ink-muted">{salutation(prenomDuProfil(profil?.nom))}</p>
          <h1 className="display text-ink">{TEXTES_ACCUEIL.titre}</h1>
          <p className="body text-ink-muted">{TEXTES_ACCUEIL.sousTitre}</p>
        </header>
        <Suggestions surEnvoyer={(q) => void envoyer(q)} desactive={enCours || limite.restant !== null} />
      </div>

      <div
        data-testid="zone-compositeur"
        style={decalage ? { transform: `translateY(-${decalage}px)` } : undefined}
        className={cn(
          "sticky bottom-0 z-10 mt-auto bg-bg pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]",
          !aEnvoye && "min-[821px]:static min-[821px]:mt-0 min-[821px]:bg-transparent min-[821px]:pb-0",
        )}
      >
        <DialoguePii sessionId={null} texte={texte} changer={changer} apres={() => setFocusCompositeur((n) => n + 1)} />
        {code !== null && <MessageErreurEnvoi code={code} />}
        <Composer
          valeur={texte}
          surChangement={surChangement}
          surEnvoyer={envoyer}
          erreur={erreur ?? (code === "QUESTION_TROP_LONGUE" ? "QUESTION_TROP_LONGUE" : null)}
          envoiEnCours={enCours}
          focusCle={focusCompositeur}
        />
      </div>
    </div>
  );
}
