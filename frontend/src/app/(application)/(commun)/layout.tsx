import type { ReactNode } from "react";
import { ControleEspace } from "@/components/garde-espace";

// Pages accessibles aux deux rôles (Paramètres).
export default function EspaceCommun({ children }: { children: ReactNode }) {
  return <ControleEspace espace="tous">{children}</ControleEspace>;
}
