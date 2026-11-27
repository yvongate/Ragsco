"use client";

import { definirFournisseurDeJeton } from "@/lib/api/client";
import { jetonCourant } from "@/lib/auth/supabase";

// Installe le fournisseur de jeton du client d'API (idempotent, lecture paresseuse : le client
// Supabase n'est créé qu'au premier appel authentifié, jamais pendant le rendu serveur).
export function InstallateurJeton() {
  definirFournisseurDeJeton(jetonCourant);
  return null;
}
