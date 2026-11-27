import { Loader } from "lucide-react";
import { TEXTES_REVEIL } from "@/lib/messages";

/**
 * Bandeau « Réveil du serveur… » de l'envoi (story 3.13), au-dessus du compositeur : l'envoi reste sans réponse depuis
 * plus de 8 s et est rejoué toutes les 3 s avec le même identifiant. Même présentation calme que le bandeau global
 * (fond `surface`, texte atténué, jamais de couleur d'erreur) ; il disparaît à la première réponse.
 */
export function BandeauReveilEnvoi() {
  return (
    <div
      data-testid="bandeau-reveil-envoi"
      className="body mb-2 flex items-center gap-3 rounded-md border border-border bg-surface p-3 text-ink-muted"
    >
      <Loader aria-hidden="true" className="pulse-lent size-5 shrink-0" />
      <p>
        <span className="label block">{TEXTES_REVEIL.titre}</span>
        <span className="block">{TEXTES_REVEIL.sousTexte}</span>
      </p>
    </div>
  );
}
