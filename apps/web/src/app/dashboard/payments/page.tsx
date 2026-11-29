"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";
import { Modal } from "@/components/kit";
import { Alert, Button, Card, cx, errorText, Field, Select } from "@/components/ui";
import { api, fmt, Listing, Party, post } from "@/lib/api";
import { can, useAuth } from "@/lib/auth";

type Direction = "in" | "out";

interface Payment {
  id: string;
  number: string;
  direction: Direction;
  party_id: string;
  party_name: string;
  pay_date: string;
  amount: string;
  allocated: string;
  method: string;
  reference: string | null;
  allocations: { document_id: string; number: string | null; amount: string }[];
}
interface OpenDoc {
  id: string;
  number: string;
  doc_date: string;
  due_date: string | null;
  total: string;
  outstanding: string;
}

const METHODS = [
  ["bank_transfer", "Bank transfer"],
  ["cash", "Cash"],
  ["cheque", "Cheque"],
  ["online", "Online (Raast, JazzCash, Easypaisa, card)"],
  ["other", "Other"],
] as const;

function PaymentForm({ direction, presetParty, onDone }: { direction: Direction; presetParty: string; onDone: () => void }) {
  const [parties, setParties] = useState<Party[]>([]);
  const [partyId, setPartyId] = useState(presetParty);
  const [docs, setDocs] = useState<OpenDoc[]>([]);
  const [alloc, setAlloc] = useState<Record<string, string>>({});
  const [amount, setAmount] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<Listing<Party>>(`/parties?type=${direction === "in" ? "customer" : "supplier"}&limit=200`)
      .then((r) => setParties(r.items))
      .catch((e) => setError(errorText(e)));
  }, [direction]);

  useEffect(() => {
    setAlloc({});
    if (!partyId) return setDocs([]);
    api<OpenDoc[]>(`/documents/outstanding?party_id=${partyId}&direction=${direction}`)
      .then(setDocs)
      .catch((e) => setError(errorText(e)));
  }, [partyId, direction]);

  const allocated = Object.values(alloc).reduce((s, v) => s + (Number(v) || 0), 0);

  function autoAllocate() {
    let left = Number(amount) || 0;
    const next: Record<string, string> = {};
    for (const d of docs) {
      if (left <= 0) break;
      const take = Math.min(left, Number(d.outstanding));
      next[d.id] = take.toFixed(2);
      left = Math.round((left - take) * 100) / 100;
    }
    setAlloc(next);
  }

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    setBusy(true);
    setError(null);
    try {
      await post("/payments", {
        direction,
        party_id: partyId,
        amount,
        pay_date: f.get("pay_date") || undefined,
        method: f.get("method"),
        reference: f.get("reference") || undefined,
        allocations: Object.entries(alloc)
          .filter(([, v]) => Number(v) > 0)
          .map(([document_id, v]) => ({ document_id, amount: v })),
      });
      onDone();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      {error && <Alert>{error}</Alert>}
      <div className="grid grid-cols-2 gap-4">
        <Select label={direction === "in" ? "Customer" : "Supplier"} value={partyId} onChange={(e) => setPartyId(e.target.value)} required>
          <option value="">Select…</option>
          {parties.map((p) => (
            <option key={p.id} value={p.id}>
              {p.code}: {p.name}
            </option>
          ))}
        </Select>
        <Field label="Amount (PKR)" type="number" step="0.01" min="0.01" required value={amount} onChange={(e) => setAmount(e.target.value)} />
        <Field label="Date" name="pay_date" type="date" defaultValue={new Date().toISOString().slice(0, 10)} />
        <Select label="Method" name="method" defaultValue="bank_transfer">
          {METHODS.map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </Select>
        <Field label="Reference" name="reference" placeholder="Cheque no. / bank ref" maxLength={64} />
      </div>
      {partyId && (
        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-medium">Apply to open {direction === "in" ? "invoices" : "bills"}</h3>
            {docs.length > 0 && (
              <Button type="button" variant="ghost" className="text-xs" onClick={autoAllocate} disabled={!Number(amount)}>
                Oldest first
              </Button>
            )}
          </div>
          {docs.length === 0 ? (
            <p className="text-sm text-slate-500">Nothing outstanding. The full amount stays on account.</p>
          ) : (
            <table className="w-full text-sm [&_td]:pr-3 [&_th]:pr-3">
              <thead className="text-left text-xs text-slate-500 uppercase">
                <tr>
                  <th className="pb-1">Number</th>
                  <th className="pb-1">Due</th>
                  <th className="pb-1 text-right">Outstanding</th>
                  <th className="w-36 pb-1 text-right">Apply</th>
                </tr>
              </thead>
              <tbody>
                {docs.map((d) => (
                  <tr key={d.id}>
                    <td className="py-1 font-mono text-xs">{d.number}</td>
                    <td className="py-1">{d.due_date ?? d.doc_date}</td>
                    <td className="py-1 text-right tabular-nums">{fmt.money(d.outstanding)}</td>
                    <td className="py-1">
                      <input
                        aria-label={`Apply to ${d.number}`}
                        type="number"
                        step="0.01"
                        min="0"
                        max={d.outstanding}
                        value={alloc[d.id] ?? ""}
                        onChange={(e) => setAlloc((a) => ({ ...a, [d.id]: e.target.value }))}
                        className="w-full rounded-md border border-slate-300 px-2 py-1 text-right"
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <p className={cx("text-right text-sm", allocated > (Number(amount) || 0) ? "text-red-700" : "text-slate-600")}>
            Applied {fmt.money(String(allocated))} · on account {fmt.money(String(Math.max(0, (Number(amount) || 0) - allocated)))}
          </p>
        </div>
      )}
      <Button type="submit" disabled={busy || !partyId || !Number(amount)}>
        {busy ? "Saving…" : direction === "in" ? "Record receipt" : "Record payment"}
      </Button>
    </form>
  );
}

function PaymentsInner() {
  const { me } = useAuth();
  const params = useSearchParams();
  const editable = can.finance(me);
  const [direction, setDirection] = useState<Direction>((params.get("direction") as Direction) ?? "in");
  const [open, setOpen] = useState(!!params.get("party") && editable);
  const [data, setData] = useState<Listing<Payment>>({ items: [], total: 0 });
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await api<Listing<Payment>>(`/payments?direction=${direction}&limit=100`));
    } catch (e) {
      setError(errorText(e));
    }
  }, [direction]);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div className="max-w-6xl space-y-6">
      <div className="flex items-end justify-between">
        <h1 className="text-2xl font-semibold">Payments</h1>
        {editable && <Button onClick={() => setOpen(true)}>{direction === "in" ? "Record receipt" : "Record payment"}</Button>}
      </div>
      {error && <Alert>{error}</Alert>}
      <Card
        title={`${data.total} ${direction === "in" ? "receipts from customers" : "payments to suppliers"}`}
        actions={
          <div className="flex rounded-md border border-slate-300 text-sm">
            {(["in", "out"] as Direction[]).map((d) => (
              <button key={d} onClick={() => setDirection(d)} className={cx("px-3 py-1.5", direction === d ? "bg-emerald-700 text-white" : "text-slate-700 hover:bg-slate-50")}>
                {d === "in" ? "Receipts" : "Payments"}
              </button>
            ))}
          </div>
        }
      >
        <table className="w-full text-sm [&_td]:pr-3 [&_th]:pr-3">
          <thead className="text-left text-xs text-slate-500 uppercase">
            <tr>
              <th className="pb-2">Number</th>
              <th className="pb-2">Date</th>
              <th className="pb-2">{direction === "in" ? "Customer" : "Supplier"}</th>
              <th className="pb-2">Method</th>
              <th className="pb-2">Applied to</th>
              <th className="pb-2 text-right">Amount</th>
              <th className="pb-2 text-right">On account</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {data.items.map((p) => (
              <tr key={p.id}>
                <td className="py-2 font-mono text-xs">{p.number}</td>
                <td className="py-2">{p.pay_date}</td>
                <td className="py-2 font-medium">{p.party_name}</td>
                <td className="py-2 capitalize">{p.method.replace("_", " ")}</td>
                <td className="py-2 text-xs">
                  {p.allocations.map((a) => (
                    <Link key={a.document_id} href={`/dashboard/documents/${a.document_id}`} className="mr-2 font-mono text-emerald-800 hover:underline">
                      {a.number}
                    </Link>
                  ))}
                </td>
                <td className="py-2 text-right tabular-nums">{fmt.money(p.amount)}</td>
                <td className="py-2 text-right tabular-nums">{fmt.money(String(Number(p.amount) - Number(p.allocated)))}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
      <Modal title={direction === "in" ? "Record a customer receipt" : "Record a supplier payment"} open={open} onClose={() => setOpen(false)} wide>
        <PaymentForm
          direction={direction}
          presetParty={params.get("party") ?? ""}
          onDone={() => {
            setOpen(false);
            load();
          }}
        />
      </Modal>
    </div>
  );
}

export default function PaymentsPage() {
  return (
    <Suspense>
      <PaymentsInner />
    </Suspense>
  );
}
