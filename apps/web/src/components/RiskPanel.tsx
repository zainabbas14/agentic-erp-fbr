"use client";

import { useEffect, useState } from "react";
import { Card, cx } from "@/components/ui";
import { api } from "@/lib/api";

interface Finding {
  level: "warning" | "info";
  code: string;
  message: string;
}

/** Things that are allowed but usually mistakes: shown before posting a sales invoice. */
export function RiskPanel({ docId, version }: { docId: string; version: string }) {
  const [findings, setFindings] = useState<Finding[] | null>(null);
  useEffect(() => {
    api<Finding[]>(`/documents/${docId}/risk`)
      .then(setFindings)
      .catch(() => setFindings(null));
  }, [docId, version]);
  if (!findings || findings.length === 0) return null;
  return (
    <Card title="Before you post">
      <ul className="space-y-1 text-sm">
        {findings.map((f, i) => (
          <li key={i} className={cx(f.level === "warning" ? "text-amber-800" : "text-slate-600")}>
            {f.level === "warning" ? "⚠" : "ℹ"} {f.message}
          </li>
        ))}
      </ul>
    </Card>
  );
}
