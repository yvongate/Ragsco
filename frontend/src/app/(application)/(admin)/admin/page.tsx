import type { Metadata } from "next";
import { PageTableauDeBord } from "@/components/admin/page-tableau-de-bord";
import { TEXTES_TABLEAU_DE_BORD } from "@/lib/messages";

export const metadata: Metadata = { title: TEXTES_TABLEAU_DE_BORD.titre };

export default function Administration() {
  return <PageTableauDeBord />;
}
