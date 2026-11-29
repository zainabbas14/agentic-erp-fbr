"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Alert, Button, Card, cx, errorText, Field, Select } from "@/components/ui";
import { api, currentToken, fmt, Listing, Party } from "@/lib/api";
import { can, useAuth } from "@/lib/auth";

type Tab = "statement" | "aging" | "tax";

interface Statement {
  party_name: string;
  opening_balance: string;
  closing_balance: string;
  entries: { entry_date: string; kind: string; number: string; source_id: string; debit: string; credit: string; balance: string }[];
}
interface Aging {
  party_id: string;
  code: string;
  name: string;
  current: string;
  d1_30: string;
  d31_60: string;
  d61_90: string;
  d90_plus: string;
  total: string;
}
interface TaxReg {
  rows: { doc_date: string; number: string; doc_type: string; party_name: string; registration_type: string | null; ntn_or_cnic: string | null; value_excl_tax: string; sales_tax: string; further_tax: string; total: string }[];
  value_excl_tax: string;
  sales_tax: string;
  further_tax: string;
  total: string;
}

const KIND_LABEL: Record<string, string> = {
  sales_invoice: "Invoice",
  credit_note: "Credit note",
  purchase_bill: "Bill",
  receipt: "Receipt",
  payment: "Payment",
};

function monthStart() {
  const d = new Date();
  return new Date(d.getFullYear(), d.getMonth(), 1).toISOString().slice(0, 10);
}
const today = () => new Date().toISOString().slice(0, 10);

function StatementTab() {
  const [parties, setParties] = useState<Party[]>([]);
  const [partyId, setPartyId] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [st, setSt] = useState<Statement | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Listing<Party>>("/parties?limit=200").then((r) => setParties(r.items)).catch((e) => setError(errorText(e)));
  }, []);
  useEffect(() => {
    if (!partyId) return setSt(null);
    const p = new URLSearchParams();
    if (from) p.set("from", from);
    if (to) p.set("to", to);
    api<Statement>(`/reports/statement/${partyId}?${p}`).then(setSt).catch((e) => setError(errorText(e)));
  }, [partyId, from, to]);

  return (
    <Card>
      {error && <Alert>{error}</Alert>}
      <div className="grid grid-cols-3 gap-4">
        <Select label="Customer / supplier" value={partyId} onChange={(e) => setPartyId(e.target.value)}>
          <option value="">Select…</option>
          {parties.map((p) => (
            <option key={p.id} value={p.id}>
              {p.code}: {p.name}
            </option>
          ))}
        </Select>
        <Field label="From" type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
        <Field label="To" type="date" value={to} onChange={(e) => setTo(e.target.value)} />
      </div>
      {st && (
        <table className="mt-5 w-full text-sm [&_td]:pr-3 [&_th]:pr-3">
          <thead className="text-left text-xs text-slate-500 uppercase">
            <tr>
              <th className="pb-2">Date</th>
              <th className="pb-2">Type</th>
              <th className="pb-2">Number</th>
              <th className="pb-2 text-right">Debit</th>
              <th className="pb-2 text-right">Credit</th>
              <th className="pb-2 text-right">Balance</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            <tr className="text-slate-500">
              <td className="py-2" colSpan={5}>
                Opening balance
              </td>
              <td className="py-2 text-right tabular-nums">{fmt.money(st.opening_balance)}</td>
            </tr>
            {st.entries.map((e, i) => (
              <tr key={i}>
                <td className="py-2">{e.entry_date}</td>
                <td className="py-2">{KIND_LABEL[e.kind] ?? e.kind}</td>
                <td className="py-2 font-mono text-xs">
                  {["receipt", "payment"].includes(e.kind) ? e.number : <Link className="text-emerald-800 hover:underline" href={`/dashboard/documents/${e.source_id}`}>{e.number}</Link>}
                </td>
                <td className="py-2 text-right tabular-nums">{Number(e.debit) ? fmt.money(e.debit) : ""}</td>
                <td className="py-2 text-right tabular-nums">{Number(e.credit) ? fmt.money(e.credit) : ""}</td>
                <td className="py-2 text-right tabular-nums">{fmt.money(e.balance)}</td>
              </tr>
            ))}
            <tr className="font-semibold">
              <td className="py-2" colSpan={5}>
                Closing balance {Number(st.closing_balance) > 0 ? "(they owe you)" : Number(st.closing_balance) < 0 ? "(you owe them / in credit)" : ""}
              </td>
              <td className="py-2 text-right tabular-nums">{fmt.money(st.closing_balance)}</td>
            </tr>
          </tbody>
        </table>
      )}
    </Card>
  );
}

function AgingTab() {
  const [kind, setKind] = useState<"receivable" | "payable">("receivable");
  const [rows, setRows] = useState<Aging[]>([]);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api<Aging[]>(`/reports/aging?kind=${kind}`).then(setRows).catch((e) => setError(errorText(e)));
  }, [kind]);
  const cols = ["current", "d1_30", "d31_60", "d61_90", "d90_plus", "total"] as const;
  const head = ["Not due", "1–30", "31–60", "61–90", "90+", "Total"];
  const sum = (k: (typeof cols)[number]) => rows.reduce((s, r) => s + Number(r[k]), 0);
  return (
    <Card
      actions={
        <Select label="" value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
          <option value="receivable">Receivables (customers owe you)</option>
          <option value="payable">Payables (you owe suppliers)</option>
        </Select>
      }
      title="Days overdue"
    >
      {error && <Alert>{error}</Alert>}
      <table className="w-full text-sm [&_td]:pr-3 [&_th]:pr-3">
        <thead className="text-left text-xs text-slate-500 uppercase">
          <tr>
            <th className="pb-2">Party</th>
            {head.map((h) => (
              <th key={h} className="pb-2 text-right">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {rows.map((r) => (
            <tr key={r.party_id}>
              <td className="py-2 font-medium">{r.name}</td>
              {cols.map((c) => (
                <td key={c} className={cx("py-2 text-right tabular-nums", c === "d90_plus" && Number(r[c]) > 0 && "text-red-700", c === "total" && "font-medium")}>
                  {Number(r[c]) ? fmt.money(r[c]) : "—"}
                </td>
              ))}
            </tr>
          ))}
          {rows.length > 0 && (
            <tr className="font-semibold">
              <td className="py-2">Total</td>
              {cols.map((c) => (
                <td key={c} className="py-2 text-right tabular-nums">
                  {fmt.money(String(sum(c)))}
                </td>
              ))}
            </tr>
          )}
          {rows.length === 0 && (
            <tr>
              <td colSpan={7} className="py-8 text-center text-slate-500">
                Nothing outstanding.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </Card>
  );
}

function TaxTab() {
  const [kind, setKind] = useState<"output" | "input">("output");
  const [from, setFrom] = useState(monthStart());
  const [to, setTo] = useState(today());
  const [reg, setReg] = useState<TaxReg | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api<TaxReg>(`/reports/tax-register?kind=${kind}&from=${from}&to=${to}`).then(setReg).catch((e) => setError(errorText(e)));
  }, [kind, from, to]);

  async function download() {
    // Goes through the authenticated API client, then hands the browser a file.
    const res = await fetch(`/api/reports/tax-register?kind=${kind}&from=${from}&to=${to}&format=csv`, {
      headers: { Authorization: `Bearer ${currentToken()}` },
    });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(await res.blob());
    a.download = `${kind}-tax-${from}-${to}.csv`;
    a.click();
  }

  return (
    <Card>
      {error && <Alert>{error}</Alert>}
      <div className="grid grid-cols-[1fr_1fr_1fr_auto] items-end gap-4">
        <Select label="Register" value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
          <option value="output">Output tax (sales)</option>
          <option value="input">Input tax (purchases)</option>
        </Select>
        <Field label="From" type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
        <Field label="To" type="date" value={to} onChange={(e) => setTo(e.target.value)} />
        <Button variant="ghost" onClick={download}>
          Download CSV
        </Button>
      </div>
      {reg && (
        <table className="mt-5 w-full text-sm [&_td]:pr-3 [&_th]:pr-3">
          <thead className="text-left text-xs text-slate-500 uppercase">
            <tr>
              <th className="pb-2">Date</th>
              <th className="pb-2">Number</th>
              <th className="pb-2">Party</th>
              <th className="pb-2">NTN / CNIC</th>
              <th className="pb-2 text-right">Value excl. tax</th>
              <th className="pb-2 text-right">Sales tax</th>
              {kind === "output" && <th className="pb-2 text-right">Further tax</th>}
              <th className="pb-2 text-right">Total</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {reg.rows.map((r) => (
              <tr key={r.number}>
                <td className="py-2">{r.doc_date}</td>
                <td className="py-2 font-mono text-xs">{r.number}</td>
                <td className="py-2">
                  {r.party_name} {r.registration_type === "unregistered" && <span className="text-xs text-slate-500">(unreg.)</span>}
                </td>
                <td className="py-2 font-mono text-xs">{r.ntn_or_cnic ?? "—"}</td>
                <td className="py-2 text-right tabular-nums">{fmt.money(r.value_excl_tax)}</td>
                <td className="py-2 text-right tabular-nums">{fmt.money(r.sales_tax)}</td>
                {kind === "output" && <td className="py-2 text-right tabular-nums">{fmt.money(r.further_tax)}</td>}
                <td className="py-2 text-right tabular-nums">{fmt.money(r.total)}</td>
              </tr>
            ))}
            <tr className="font-semibold">
              <td className="py-2" colSpan={4}>
                Total ({reg.rows.length} documents)
              </td>
              <td className="py-2 text-right tabular-nums">{fmt.money(reg.value_excl_tax)}</td>
              <td className="py-2 text-right tabular-nums">{fmt.money(reg.sales_tax)}</td>
              {kind === "output" && <td className="py-2 text-right tabular-nums">{fmt.money(reg.further_tax)}</td>}
              <td className="py-2 text-right tabular-nums">{fmt.money(reg.total)}</td>
            </tr>
          </tbody>
        </table>
      )}
    </Card>
  );
}

export default function ReportsPage() {
  const { me } = useAuth();
  const finance = can.finance(me);
  const [tab, setTab] = useState<Tab>("statement");
  const tabs: [Tab, string][] = [["statement", "Party statement"], ...(finance ? ([["aging", "Aging"], ["tax", "Sales tax registers"]] as [Tab, string][]) : [])];
  return (
    <div className="max-w-6xl space-y-6">
      <div className="flex items-end justify-between">
        <h1 className="text-2xl font-semibold">Reports</h1>
        <div className="flex rounded-md border border-slate-300 text-sm">
          {tabs.map(([t, l]) => (
            <button key={t} onClick={() => setTab(t)} className={cx("px-3 py-1.5", tab === t ? "bg-emerald-700 text-white" : "text-slate-700 hover:bg-slate-50")}>
              {l}
            </button>
          ))}
        </div>
      </div>
      {tab === "statement" && <StatementTab />}
      {tab === "aging" && <AgingTab />}
      {tab === "tax" && <TaxTab />}
    </div>
  );
}
