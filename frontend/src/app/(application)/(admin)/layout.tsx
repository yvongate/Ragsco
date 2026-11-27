import type { ReactNode } from "react";
import { ControleEspace } from "@/components/garde-espace";

// Contrôle d'espace Administrateur (GET /api/v1/admin/acces).
export default function EspaceAdministrateur({ children }: { children: ReactNode }) {
  return <ControleEspace espace="admin">{children}</ControleEspace>;
}
