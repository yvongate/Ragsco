import type { ReactNode } from "react";
import { ControleEspace } from "@/components/garde-espace";

// Contrôle d'espace Étudiant (un Administrateur est renvoyé vers /admin).
export default function EspaceEtudiant({ children }: { children: ReactNode }) {
  return <ControleEspace espace="etudiant">{children}</ControleEspace>;
}
