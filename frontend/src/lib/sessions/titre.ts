// Titre d'une session à l'affichage (story 4.5) : un titre sans aucun caractère visible (invisibles, contrôle, blancs,
// remplisseurs U+3164 et U+2800…) est traité comme l'absence de titre.

const NON_VISIBLES = /[\p{Cc}\p{Cf}\p{Cs}\p{Zs}\p{Zl}\p{Zp}\sㅤ⠀ᅟᅠﾠ᠎]/gu;

export function titreVisible(titre: string | null | undefined): titre is string {
  return typeof titre === "string" && titre.replace(NON_VISIBLES, "").length > 0;
}
