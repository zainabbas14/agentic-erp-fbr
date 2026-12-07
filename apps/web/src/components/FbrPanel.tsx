"use client";

import { useState } from "react";
import { FbrBadge } from "@/components/DocList";
import { Modal } from "@/components/kit";
import { Alert, Button, Card, errorText } from "@/components/ui";
import { api, post } from "@/lib/api";
import { can, useAuth } from "@/lib/auth";
import { Doc } from "@/lib/docs";

interface Attempt {
  id: number;
  endpoint: string;
  http_status: number | null;
  outcome: string;
  error: string | null;
  duration_ms: number;
  request: unknown;
  response: unknown;
  created_at: string;
}
interface Validation {
  valid: boolean;
  outcome: string;
  errors: { item: string; code: string; message: string }[];
  message: string | null;
}

function ErrorList({ errors }: { errors: { item: string; code: string; message: string }[] }) {
  return (
    <ul className="space-y-1 text-sm">
      {errors.map((e, i) => (
        <li key={i}>
          {e.item && <span className="font-medium">Line {e.item}: </span>}
          {e.message}
          {e.code && <span className="ml-1 font-mono text-xs text-slate-500">[{e.code}]</span>}
        </li>
      ))}
    </ul>
  );
}

/** FBR state for a sales invoice: status, FBR number, errors, retry, validation, attempt log. */
export function FbrPanel({ doc, onChange }: { doc: Doc; onChange: (d: Doc) => void }) {
  const { me } = useAuth();
  const [check, setCheck] = useState<Validation | null>(null);
  const [log, setLog] = useState<Attempt[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  const refresh = () => run(async () => onChange(await api<Doc>(`/documents/${doc.id}`)));
  const isDraft = doc.status === "draft";

  return (
    <Card
      title="FBR digital invoicing"
      actions={
        <div className="flex gap-2">
          {isDraft && (
            <Button variant="ghost" className="text-xs" disabled={busy} onClick={() => run(async () => setCheck(await post<Validation>(`/documents/${doc.id}/fbr/validate`)))}>
              Check with FBR
            </Button>
          )}
          {doc.fbr_status === "pending" && (
            <Button variant="ghost" className="text-xs" disabled={busy} onClick={refresh}>
              Refresh
            </Button>
          )}
          {doc.fbr_status === "failed" && can.finance(me) && (
            <Button className="text-xs" disabled={busy} onClick={() => run(async () => (await post(`/documents/${doc.id}/fbr/retry`), await refresh()))}>
              Retry now
            </Button>
          )}
          {doc.fbr_attempts > 0 && can.finance(me) && (
            <Button variant="ghost" className="text-xs" onClick={() => run(async () => setLog(await api<Attempt[]>(`/documents/${doc.id}/fbr/attempts`)))}>
              Attempt log
            </Button>
          )}
        </div>
      }
    >
      {error && <Alert>{error}</Alert>}
      {isDraft ? (
        <div className="space-y-2 text-sm text-slate-600">
          <p>When you post this invoice it is sent to FBR automatically. Check it first to catch problems while it can still be edited.</p>
          {check && (check.valid ? <Alert tone="ok">{check.message}</Alert> : <Alert><ErrorList errors={check.errors} /></Alert>)}
        </div>
      ) : (
        <div className="space-y-3 text-sm">
          <div className="flex items-center gap-3">
            <FbrBadge status={doc.fbr_status} />
            {doc.fbr_invoice_number && (
              <span>
                FBR invoice no. <span className="font-mono font-medium">{doc.fbr_invoice_number}</span>
                {doc.fbr_dated && <span className="text-slate-500"> · {doc.fbr_dated}</span>}
              </span>
            )}
            {doc.fbr_status === "pending" && (
              <span className="text-slate-500">
                {doc.fbr_attempts === 0 ? "Queued, sending shortly." : `Attempt ${doc.fbr_attempts} didn't go through; retrying automatically.`}
              </span>
            )}
          </div>
          {doc.fbr_errors && doc.fbr_errors.length > 0 && doc.fbr_status !== "accepted" && (
            <div className={doc.fbr_status === "pending" ? "text-slate-600" : ""}>
              {doc.fbr_status === "rejected" ? (
                <Alert>
                  <p className="mb-1 font-medium">FBR rejected this invoice:</p>
                  <ErrorList errors={doc.fbr_errors} />
                  <p className="mt-2">Posted invoices can&apos;t be edited. Issue a credit note for it, then a corrected invoice.</p>
                </Alert>
              ) : (
                <ErrorList errors={doc.fbr_errors} />
              )}
            </div>
          )}
        </div>
      )}
      <Modal title="Calls made to FBR" open={log !== null} onClose={() => setLog(null)} wide>
        <ul className="space-y-4 text-sm">
          {log?.map((a) => (
            <li key={a.id} className="rounded border border-slate-200 p-3">
              <p>
                <span className="font-mono">{a.endpoint}</span> · {new Date(a.created_at).toLocaleString()} · HTTP {a.http_status ?? "no response"} ·{" "}
                <strong>{a.outcome}</strong> · {a.duration_ms} ms
              </p>
              {a.error && <p className="text-red-700">{a.error}</p>}
              <details className="mt-2">
                <summary className="cursor-pointer text-slate-600">Request and response JSON</summary>
                <pre className="mt-2 max-h-80 overflow-auto rounded bg-slate-50 p-2 text-xs">{JSON.stringify({ request: a.request, response: a.response }, null, 2)}</pre>
              </details>
            </li>
          ))}
        </ul>
      </Modal>
    </Card>
  );
}
