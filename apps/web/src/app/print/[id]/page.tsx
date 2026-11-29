"use client";

import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { api, fmt } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { Doc, DOC } from "@/lib/docs";

const SALE_TYPE: Record<string, string> = {
  standard: "Standard",
  reduced: "Reduced",
  third_schedule: "3rd Sch.",
  exempt: "Exempt",
  zero_rated: "Zero-rated",
};

/** Printable document. FBR invoice number and QR code are added in M3. */
export default function PrintPage() {
  const { id } = useParams<{ id: string }>();
  const { me, loading } = useAuth();
  const [doc, setDoc] = useState<Doc | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (loading) return;
    api<Doc>(`/documents/${id}`).then(setDoc).catch((e) => setError(String(e.message ?? e)));
  }, [id, loading]);

  if (error) return <p className="p-8 text-red-700">{error}</p>;
  if (!doc || !me) return <p className="p-8 text-slate-500">Loading…</p>;
  const t = me.tenant;
  const isSale = DOC[doc.doc_type].side === "sales";
  const title = doc.doc_type === "sales_invoice" ? "Sales Tax Invoice" : DOC[doc.doc_type].label;

  return (
    <main className="mx-auto max-w-4xl bg-white p-10 text-sm text-slate-900 print:p-0">
      <div className="mb-6 flex justify-end print:hidden">
        <button onClick={() => window.print()} className="rounded-md bg-emerald-700 px-3 py-1.5 text-white">
          Print / save as PDF
        </button>
      </div>
      <header className="flex items-start justify-between border-b border-slate-300 pb-4">
        <div>
          <h1 className="text-xl font-bold">{t.name}</h1>
          {t.address && <p>{t.address}</p>}
          <p>
            NTN {t.ntn ?? "—"} · STRN {t.strn ?? "—"}
            {t.province && ` · ${t.province}`}
          </p>
        </div>
        <div className="text-right">
          <h2 className="text-lg font-semibold uppercase">{title}</h2>
          <p className="font-mono">{doc.number}</p>
          <p>Date: {doc.doc_date}</p>
          {doc.due_date && <p>{doc.doc_type === "quotation" ? "Valid until" : "Due"}: {doc.due_date}</p>}
          {doc.doc_type === "sales_invoice" && <p className="mt-1 text-xs text-slate-500">FBR invoice no.: pending</p>}
        </div>
      </header>

      <section className="grid grid-cols-2 gap-6 py-4">
        <div>
          <p className="text-xs text-slate-500 uppercase">{isSale ? "Bill to" : "Supplier"}</p>
          <p className="font-semibold">{doc.party_name}</p>
          {doc.party_address && <p>{doc.party_address}</p>}
          <p>
            {doc.party_registration_type === "registered" ? "Registered" : "Unregistered"}
            {doc.party_ntn && ` · NTN ${doc.party_ntn}`}
            {doc.party_cnic && ` · CNIC ${doc.party_cnic}`}
            {doc.party_strn && ` · STRN ${doc.party_strn}`}
          </p>
          {doc.party_province && <p>{doc.party_province}</p>}
        </div>
        <div className="text-right">
          {doc.reference && <p>Reference: {doc.reference}</p>}
          {doc.source && <p>Against: {doc.source.number}</p>}
        </div>
      </section>

      <table className="w-full border-collapse text-xs">
        <thead>
          <tr className="border-y border-slate-400 text-left">
            <th className="py-1.5 pr-2">#</th>
            <th className="py-1.5 pr-2">Description</th>
            <th className="py-1.5 pr-2">HS code</th>
            <th className="py-1.5 pr-2 text-right">Qty</th>
            <th className="py-1.5 pr-2 text-right">Rate</th>
            <th className="py-1.5 pr-2 text-right">Value excl. tax</th>
            <th className="py-1.5 pr-2 text-right">Tax</th>
            <th className="py-1.5 pr-2 text-right">Sales tax</th>
            {Number(doc.further_tax_total) > 0 && <th className="py-1.5 pr-2 text-right">Further tax</th>}
            <th className="py-1.5 text-right">Total</th>
          </tr>
        </thead>
        <tbody>
          {doc.lines.map((l) => (
            <tr key={l.id} className="border-b border-slate-200">
              <td className="py-1.5 pr-2">{l.line_no}</td>
              <td className="py-1.5 pr-2">{l.description}</td>
              <td className="py-1.5 pr-2 font-mono">{l.hs_code ?? ""}</td>
              <td className="py-1.5 pr-2 text-right">
                {fmt.qty(l.qty)} {l.uom === "Numbers, pieces, units" ? "pcs" : l.uom}
              </td>
              <td className="py-1.5 pr-2 text-right">{fmt.money(l.unit_price)}</td>
              <td className="py-1.5 pr-2 text-right">{fmt.money(l.value_excl_tax)}</td>
              <td className="py-1.5 pr-2 text-right">{l.sale_type === "standard" || l.sale_type === "reduced" ? `${Number(l.tax_rate)}%` : SALE_TYPE[l.sale_type]}</td>
              <td className="py-1.5 pr-2 text-right">{fmt.money(l.sales_tax)}</td>
              {Number(doc.further_tax_total) > 0 && <td className="py-1.5 pr-2 text-right">{fmt.money(l.further_tax)}</td>}
              <td className="py-1.5 text-right">{fmt.money(l.line_total)}</td>
            </tr>
          ))}
        </tbody>
      </table>

      <dl className="mt-4 ml-auto grid w-72 grid-cols-2 gap-y-1">
        <dt>Value excl. tax</dt>
        <dd className="text-right">{fmt.money(doc.subtotal)}</dd>
        <dt>Sales tax</dt>
        <dd className="text-right">{fmt.money(doc.sales_tax_total)}</dd>
        {Number(doc.further_tax_total) > 0 && (
          <>
            <dt>Further tax</dt>
            <dd className="text-right">{fmt.money(doc.further_tax_total)}</dd>
          </>
        )}
        <dt className="border-t border-slate-400 pt-1 font-bold">Total (PKR)</dt>
        <dd className="border-t border-slate-400 pt-1 text-right font-bold">{fmt.money(doc.total)}</dd>
      </dl>
      {doc.notes && <p className="mt-6 text-slate-600">{doc.notes}</p>}
      <footer className="mt-10 border-t border-slate-200 pt-2 text-center text-xs text-slate-400">Generated by agentic-erp-fbr</footer>
    </main>
  );
}
