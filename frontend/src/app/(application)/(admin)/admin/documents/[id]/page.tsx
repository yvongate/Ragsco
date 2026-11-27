import type { Metadata } from "next";
import { PageDetailDocument } from "@/components/documents/page-detail-document";
import { TEXTES_DETAIL } from "@/lib/messages";

export const metadata: Metadata = { title: TEXTES_DETAIL.titre };

export default async function PageDetailDocumentAdmin({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  // `key` : un autre identifiant remonte l'écran (aucun état de l'ancien Document ne survit).
  return <PageDetailDocument key={id} id={id} />;
}
