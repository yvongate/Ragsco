"use client";

import { useEffect } from "react";
import { verifierSante } from "@/lib/api/client";

// Appel GET /health non bloquant au chargement : réveille le serveur gratuit.
// Un échec est silencieux (aucune erreur montrée).
export function ReveilServeur() {
  useEffect(() => {
    const controleur = new AbortController();
    verifierSante(controleur.signal).catch(() => {});
    return () => controleur.abort();
  }, []);
  return null;
}
