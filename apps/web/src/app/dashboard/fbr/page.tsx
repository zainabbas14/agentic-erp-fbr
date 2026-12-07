"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { FbrBadge } from "@/components/DocList";
import { Alert, Card, cx, errorText } from "@/components/ui";
import { api, fmt, Listing } from "@/lib/api";
import { DocSummary, FBR_LABEL, FBR_TONE, FbrStatus } from "@/lib/docs";

const ORDER: FbrStatus[] = ["pending", "accepted", "rejected", "failed"];

export default function FbrPage() {
  const [counts, setCounts] = useState<Record<FbrStatus, number> | null>(null);
  const [filter, setFilter] = useState<FbrStatus | "">("");
  const [rows, setRows] = useState<DocSummary[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [c, list] = await Promise.all([
        api<Record<FbrStatus, number>>("/fbr/summary"),
        api<Listing<DocSummary>>(`/fbr/submissions${filter ? `?status=${filter}` : ""}`),
      ]);
      setCounts(c);
      setRows(list.items);
    } catch (e) {
      setError(errorText(e));
    }
  }, [filter]);

  useEffect(() => {
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [load]);

  return (
    <div className="max-w-6xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">FBR submissions</h1>
        <p className="text-sm text-slate-600">Every posted sales invoice and where it stands with FBR. Updates every few seconds.</p>
      </div>
      {error && <Alert>{error}</Alert>}
      {counts && (
        <div className="grid grid-cols-4 gap-4">
          {ORDER.map((s) => (
            <button
              key={s}
              onClick={() => setFilter(filter === s ? "" : s)}
              className={cx("rounded-lg border bg-white p-4 text-left shadow-sm", filter === s ? "border-emerald-600 ring-2 ring-emerald-600/20" : "border-slate-200")}
            >
              <span className={cx("rounded px-1.5 py-0.5 text-xs font-medium", FBR_TONE[s])}>{FBR_LABEL[s].replace("FBR: ", "")}</span>
              <p className="mt-2 text-2xl font-semibold tabular-nums">{counts[s]}</p>
            </button>
          ))}
        </div>
      )}
      <Card title={filter ? `${FBR_LABEL[filter].replace("FBR: ", "")} invoices` : "All invoices"}>
        <table className="w-full text-sm [&_td]:pr-3 [&_th]:pr-3">
          <thead className="text-left text-xs text-slate-500 uppercase">
            <tr>
              <th className="pb-2">Invoice</th>
              <th className="pb-2">Date</th>
              <th className="pb-2">Customer</th>
              <th className="pb-2">FBR status</th>
              <th className="pb-2">FBR invoice no.</th>
              <th className="pb-2 text-right">Total</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {rows.map((d) => (
              <tr key={d.id}>
                <td className="py-2 font-mono text-xs">
                  <Link className="text-emerald-800 hover:underline" href={`/dashboard/documents/${d.id}`}>
                    {d.number}
                  </Link>
                </td>
                <td className="py-2">{d.doc_date}</td>
                <td className="py-2">{d.party_name}</td>
                <td className="py-2">
                  <FbrBadge status={d.fbr_status} />
                </td>
                <td className="py-2 font-mono text-xs">{d.fbr_invoice_number ?? "—"}</td>
                <td className="py-2 text-right tabular-nums">{fmt.money(d.total)}</td>
              </tr>
            ))}
            {rows.length === 0 && (
              <tr>
                <td colSpan={6} className="py-8 text-center text-slate-500">
                  Nothing here. Turn on FBR digital invoicing in Business settings, then post a sales invoice.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </Card>
    </div>
  );
}
