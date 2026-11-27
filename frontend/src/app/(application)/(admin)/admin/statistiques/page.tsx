import type { Metadata } from "next";
import { PageStatistiques } from "@/components/admin/page-statistiques";
import { TEXTES_STATISTIQUES } from "@/lib/messages";

export const metadata: Metadata = { title: TEXTES_STATISTIQUES.titre };

export default function PageStatistiquesAdmin() {
  return <PageStatistiques />;
}
