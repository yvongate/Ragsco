import type { ReactNode } from "react";
import { GardeApplication } from "@/components/garde-espace";

// Garde et coquille uniques, persistantes entre les pages des espaces Étudiant, Administrateur
// et communs (Paramètres).
export default function Application({ children }: { children: ReactNode }) {
  return <GardeApplication>{children}</GardeApplication>;
}
