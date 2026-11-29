"use client";

import { Fragment, useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, errorText } from "@/components/ui";
import { api, AuditEntry, Member } from "@/lib/api";

interface Page {
  items: AuditEntry[];
  next_cursor: number | null;
}

function summarise(e: AuditEntry): string {
  const keys = Object.keys(e.changes);
  if (e.action === "update" && keys.length) return keys.join(", ");
  return "";
}

export default function AuditPage() {
  const [rows, setRows] = useState<AuditEntry[]>([]);
  const [cursor, setCursor] = useState<number | null>(null);
  const [names, setNames] = useState<Record<string, string>>({});
  const [open, setOpen] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (before?: number) => {
    try {
      const page = await api<Page>(`/audit-logs?limit=50${before ? `&before=${before}` : ""}`);
      setRows((r) => (before ? [...r, ...page.items] : page.items));
      setCursor(page.next_cursor);
    } catch (e) {
      setError(errorText(e));
    }
  }, []);

  useEffect(() => {
    load();
    api<Member[]>("/members")
      .then((ms) => setNames(Object.fromEntries(ms.map((m) => [m.user.id, m.user.full_name]))))
      .catch(() => undefined);
  }, [load]);

  return (
    <div className="max-w-5xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Audit log</h1>
        <p className="text-sm text-slate-600">Every change, who made it and when. Entries can&apos;t be edited or deleted.</p>
      </div>
      {error && <Alert>{error}</Alert>}
      <Card>
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-slate-500 uppercase">
            <tr>
              <th className="pb-2">When</th>
              <th className="pb-2">Who</th>
              <th className="pb-2">Action</th>
              <th className="pb-2">Entity</th>
              <th className="pb-2">Fields</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {rows.map((e) => (
              <Fragment key={e.id}>
                <tr className="cursor-pointer hover:bg-slate-50" onClick={() => setOpen(open === e.id ? null : e.id)}>
                  <td className="py-2 whitespace-nowrap text-slate-600">{new Date(e.created_at).toLocaleString()}</td>
                  <td className="py-2">{(e.actor_user_id && names[e.actor_user_id]) || "—"}</td>
                  <td className="py-2 font-mono text-xs">{e.action}</td>
                  <td className="py-2 font-mono text-xs">{e.entity_type}</td>
                  <td className="py-2 text-slate-600">{summarise(e)}</td>
                </tr>
                {open === e.id && (
                  <tr>
                    <td colSpan={5} className="bg-slate-50 p-3">
                      <pre className="overflow-x-auto text-xs">{JSON.stringify(e.changes, null, 2)}</pre>
                      <p className="mt-1 text-xs text-slate-500">
                        {e.entity_id} · IP {e.ip ?? "n/a"}
                      </p>
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
        {cursor && (
          <Button variant="ghost" className="mt-3" onClick={() => load(cursor)}>
            Load older
          </Button>
        )}
      </Card>
    </div>
  );
}
