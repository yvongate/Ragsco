"use client";

import { useSyncExternalStore } from "react";
import { abonnerMode, lireMode, modeParDefautServeur, type ModeAffichage } from "./mode";

export function useMode(): ModeAffichage {
  return useSyncExternalStore(abonnerMode, lireMode, modeParDefautServeur);
}
