"use client";

import { useSearchParams } from "next/navigation";
import { Suspense } from "react";
import { DocumentEditor } from "@/components/DocumentEditor";
import { Alert } from "@/components/ui";
import { DOC, DocType } from "@/lib/docs";

function NewDoc() {
  const type = useSearchParams().get("type") as DocType | null;
  if (!type || !(type in DOC) || type === "credit_note") return <Alert>Unknown document type.</Alert>;
  return <DocumentEditor docType={type} initial={null} />;
}

export default function NewDocumentPage() {
  return (
    <Suspense>
      <NewDoc />
    </Suspense>
  );
}
