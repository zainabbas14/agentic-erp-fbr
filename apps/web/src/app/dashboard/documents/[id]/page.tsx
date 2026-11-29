"use client";

import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { DocumentEditor } from "@/components/DocumentEditor";
import { Alert, errorText } from "@/components/ui";
import { api } from "@/lib/api";
import { Doc } from "@/lib/docs";

export default function DocumentPage() {
  const { id } = useParams<{ id: string }>();
  const [doc, setDoc] = useState<Doc | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setDoc(null);
    api<Doc>(`/documents/${id}`)
      .then(setDoc)
      .catch((e) => setError(errorText(e)));
  }, [id]);

  if (error) return <Alert>{error}</Alert>;
  if (!doc) return <p className="text-sm text-slate-500">Loading…</p>;
  // Key by id + status so the editor resets after navigation between linked documents.
  return <DocumentEditor key={doc.id} docType={doc.doc_type} initial={doc} />;
}
