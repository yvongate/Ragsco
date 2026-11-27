import type { Metadata } from "next";
import { PageEtudiants } from "@/components/etudiants/page-etudiants";
import { TEXTES_ETUDIANTS } from "@/lib/messages";

export const metadata: Metadata = { title: TEXTES_ETUDIANTS.titre };

export default function PageEtudiantsAdmin() {
  return <PageEtudiants />;
}
