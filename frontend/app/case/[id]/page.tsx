import { Suspense } from "react";

import { CaseViewer } from "@/components/CaseViewer";

// /case/42#para-17 (or /case/42?hl=17,18#para-17) opens judgment 42 with those paragraphs highlighted.
export default async function CasePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <Suspense>
      <CaseViewer id={id} />
    </Suspense>
  );
}
