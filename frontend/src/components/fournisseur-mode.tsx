"use client";

import { useLayoutEffect } from "react";
import { demarrerSuiviSysteme } from "@/lib/theme/mode";

// Réapplique le mode du cache (utile après le remontage de Strict Mode en développement) et
// suit `prefers-color-scheme` en direct. Le premier rendu est déjà correct grâce au script
// de pré-hydratation du layout racine.
export function FournisseurMode() {
  useLayoutEffect(() => demarrerSuiviSysteme(), []);
  return null;
}
