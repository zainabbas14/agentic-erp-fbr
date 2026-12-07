"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { SearchBox, useDebounced } from "@/components/kit";
import { Alert, Button, Card, cx, errorText } from "@/components/ui";
import { api, fmt, Listing } from "@/lib/api";
import { DOC, DocSummary, DocType, FBR_LABEL, FBR_TONE, FbrStatus, payState, STATUS_TONE } from "@/lib/docs";

export function FbrBadge({ status }: { status: FbrStatus | null }) {
  if (!status) return null;
  return <span className={cx("ml-1 rounded px-1.5 py-0.5 text-xs font-medium", FBR_TONE[status])}>{FBR_LABEL[status]}</span>;
}

export function StatusBadge({ status }: { status: string }) {
  return <span className={cx("rounded px-1.5 py-0.5 text-xs font-medium capitalize", STATUS_TONE[status as keyof typeof STATUS_TONE])}>{status}</span>;
}

export function DocList({ title, tabs, canCreate }: { title: string; tabs: DocType[]; canCreate: (t: DocType) => boolean }) {
  const [tab, setTab] = useState<DocType>(tabs.includes("sales_invoice") ? "sales_invoice" : tabs.includes("purchase_bill") ? "purchase_bill" : tabs[0]);
  const [q, setQ] = useState("");
  const query = useDebounced(q);
  const [data, setData] = useState<Listing<DocSummary>>({ items: [], total: 0 });
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const p = new URLSearchParams({ type: tab, limit: "100" });
    if (query) p.set("q", query);
    try {
      setData(await api<Listing<DocSummary>>(`/documents?${p}`));
    } catch (e) {
      setError(errorText(e));
    }
  }, [tab, query]);

  useEffect(() => {
    load();
  }, [load]);

  const creatable = tab !== "credit_note" && canCreate(tab);
  return (
    <div className="max-w-6xl space-y-6">
      <div className="flex items-end justify-between">
        <h1 className="text-2xl font-semibold">{title}</h1>
        {creatable && (
          <Link href={`/dashboard/documents/new?type=${tab}`}>
            <Button>New {DOC[tab].label.toLowerCase()}</Button>
          </Link>
        )}
      </div>
      {error && <Alert>{error}</Alert>}
      <Card
        title={`${data.total} ${DOC[tab].plural.toLowerCase()}`}
        actions={
          <div className="flex items-center gap-3">
            <div className="flex rounded-md border border-slate-300 text-sm">
              {tabs.map((t) => (
                <button key={t} onClick={() => setTab(t)} className={cx("px-3 py-1.5", tab === t ? "bg-emerald-700 text-white" : "text-slate-700 hover:bg-slate-50")}>
                  {DOC[t].plural}
                </button>
              ))}
            </div>
            <SearchBox value={q} onChange={setQ} placeholder="Number, party or reference" />
          </div>
        }
      >
        <table className="w-full text-sm [&_td]:pr-3 [&_th]:pr-3">
          <thead className="text-left text-xs text-slate-500 uppercase">
            <tr>
              <th className="pb-2">Number</th>
              <th className="pb-2">Date</th>
              <th className="pb-2">{DOC[tab].side === "sales" ? "Customer" : "Supplier"}</th>
              <th className="pb-2">Reference</th>
              <th className="pb-2">Status</th>
              <th className="pb-2 text-right">Total</th>
              <th className="pb-2 text-right">Outstanding</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {data.items.map((d) => {
              const pay = payState(d);
              return (
                <tr key={d.id} className="hover:bg-slate-50">
                  <td className="py-2 font-mono text-xs">
                    <Link className="text-emerald-800 hover:underline" href={`/dashboard/documents/${d.id}`}>
                      {d.number ?? "Draft"}
                    </Link>
                  </td>
                  <td className="py-2 whitespace-nowrap">{d.doc_date}</td>
                  <td className="py-2 font-medium">{d.party_name}</td>
                  <td className="py-2 text-slate-600">{d.reference ?? ""}</td>
                  <td className="py-2">
                    <StatusBadge status={d.status} />
                    {pay && <span className={cx("ml-1 text-xs", pay === "paid" ? "text-emerald-700" : "text-amber-700")}>{pay}</span>}
                    <FbrBadge status={d.fbr_status} />
                  </td>
                  <td className="py-2 text-right tabular-nums">{fmt.money(d.total)}</td>
                  <td className="py-2 text-right tabular-nums">{pay ? fmt.money(d.outstanding) : ""}</td>
                </tr>
              );
            })}
            {data.items.length === 0 && (
              <tr>
                <td colSpan={7} className="py-8 text-center text-slate-500">
                  No {DOC[tab].plural.toLowerCase()} yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </Card>
    </div>
  );
}
