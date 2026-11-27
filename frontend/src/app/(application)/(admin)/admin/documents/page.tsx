import type { Metadata } from "next";
import { Suspense } from "react";
import { PageDocuments, SqueletteListe } from "@/components/documents/page-documents";
import { TEXTES_DOCUMENTS } from "@/lib/messages";

export const metadata: Metadata = { title: TEXTES_DOCUMENTS.titre };

export default function PageDocumentsAdmin() {
  // `useSearchParams` (filtre « Voir le document existant ») exige une frontière Suspense.
  return (
    <Suspense fallback={<SqueletteListe />}>
      <PageDocuments />
    </Suspense>
  );
}
