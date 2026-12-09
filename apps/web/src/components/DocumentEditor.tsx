"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { FbrBadge, StatusBadge } from "@/components/DocList";
import { FbrPanel } from "@/components/FbrPanel";
import { RiskPanel } from "@/components/RiskPanel";
import { TextArea } from "@/components/kit";
import { Alert, Button, Card, cx, errorText, Field, Select } from "@/components/ui";
import { api, del, fmt, Listing, Party, post, Product, Warehouse } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { Doc, DOC, DocType } from "@/lib/docs";

interface LineState {
  product_id: string;
  qty: string;
  unit_price: string;
  discount: string;
  tax_rate: string;
  source_line_id: string | null;
}

const LOCKED_PRICE_TYPES: DocType[] = ["credit_note", "goods_receipt"];
const today = () => new Date().toISOString().slice(0, 10);

function toLines(doc: Doc | null): LineState[] {
  if (!doc) return [{ product_id: "", qty: "1", unit_price: "", discount: "", tax_rate: "", source_line_id: null }];
  return doc.lines.map((l) => ({
    product_id: l.product_id,
    qty: String(Number(l.qty)),
    unit_price: String(Number(l.unit_price)),
    discount: Number(l.discount) ? String(Number(l.discount)) : "",
    tax_rate: String(Number(l.tax_rate)),
    source_line_id: l.source_line_id,
  }));
}

export function DocumentEditor({ docType, initial }: { docType: DocType; initial: Doc | null }) {
  const router = useRouter();
  const { me } = useAuth();
  const meta = DOC[docType];
  const [doc, setDoc] = useState<Doc | null>(initial);
  const editable = !doc || doc.allowed_actions.includes("edit");
  const [parties, setParties] = useState<Party[]>([]);
  const [products, setProducts] = useState<Product[]>([]);
  const [warehouses, setWarehouses] = useState<Warehouse[]>([]);
  const [partyId, setPartyId] = useState(doc?.party_id ?? "");
  const [docDate, setDocDate] = useState(doc?.doc_date ?? today());
  const [dueDate, setDueDate] = useState(doc?.due_date ?? "");
  const [warehouseId, setWarehouseId] = useState(doc?.warehouse_id ?? "");
  const [reference, setReference] = useState(doc?.reference ?? "");
  const [notes, setNotes] = useState(doc?.notes ?? "");
  const [lines, setLines] = useState<LineState[]>(toLines(doc));
  const [dirty, setDirty] = useState(!doc);
  const [fbrEnabled, setFbrEnabled] = useState(!!initial?.fbr_status);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const kind = meta.side === "sales" ? "customer" : "supplier";
    Promise.all([
      api<Listing<Party>>(`/parties?type=${kind}&active=true&limit=200`),
      api<Listing<Product>>("/products?active=true&limit=200"),
      api<Warehouse[]>("/warehouses"),
      api<{ enabled: boolean }>("/fbr/settings"),
    ])
      .then(([p, pr, w, fbr]) => {
        setFbrEnabled((x) => x || fbr.enabled);
        setParties(p.items);
        setProducts(pr.items);
        setWarehouses(w.filter((x) => x.is_active));
        if (!warehouseId) setWarehouseId(w.find((x) => x.is_default)?.id ?? "");
      })
      .catch((e) => setError(errorText(e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [meta.side]);

  // While FBR is still sending, poll so the number appears without a reload.
  useEffect(() => {
    if (doc?.fbr_status !== "pending") return;
    const t = setInterval(() => {
      api<Doc>(`/documents/${doc.id}`)
        .then((d) => (d.fbr_status !== doc.fbr_status || d.fbr_attempts !== doc.fbr_attempts) && setDoc(d))
        .catch(() => undefined);
    }, 3000);
    return () => clearInterval(t);
  }, [doc?.fbr_status, doc?.fbr_attempts, doc?.id]);

  const byId = useMemo(() => Object.fromEntries(products.map((p) => [p.id, p])), [products]);
  const touch = () => setDirty(true);

  function setLine(i: number, patch: Partial<LineState>) {
    touch();
    setLines((ls) =>
      ls.map((l, j) => {
        if (j !== i) return l;
        const next = { ...l, ...patch };
        if (patch.product_id) {
          const p = byId[patch.product_id];
          next.unit_price = String(Number((meta.side === "sales" ? p?.sale_price : p?.purchase_price) ?? 0));
          next.tax_rate = String(Number(p?.tax_rate ?? 0));
        }
        return next;
      }),
    );
  }

  function payload() {
    return {
      party_id: partyId,
      doc_date: docDate || undefined,
      due_date: dueDate || undefined,
      warehouse_id: meta.stock || docType === "sales_order" || docType === "purchase_order" ? warehouseId || undefined : undefined,
      reference: reference || undefined,
      notes: notes || undefined,
      lines: lines
        .filter((l) => l.product_id && Number(l.qty) > 0)
        .map((l) => ({
          product_id: l.product_id,
          qty: l.qty,
          unit_price: l.unit_price || undefined,
          discount: l.discount || "0",
          tax_rate: l.tax_rate || undefined,
          source_line_id: l.source_line_id ?? undefined,
        })),
    };
  }

  async function run<T>(fn: () => Promise<T>): Promise<T | undefined> {
    setBusy(true);
    setError(null);
    try {
      return await fn();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  async function save(): Promise<Doc | undefined> {
    const body = payload();
    if (!body.party_id) return void setError(`Choose a ${meta.side === "sales" ? "customer" : "supplier"}`);
    if (!body.lines.length) return void setError("Add at least one line");
    return run(async () => {
      const saved = doc
        ? await api<Doc>(`/documents/${doc.id}`, { method: "PUT", body: JSON.stringify(body) })
        : await post<Doc>("/documents", { doc_type: docType, ...body });
      setDoc(saved);
      setLines(toLines(saved));
      setDirty(false);
      if (!doc) router.replace(`/dashboard/documents/${saved.id}`);
      return saved;
    });
  }

  async function finalise(action: "issue" | "post") {
    let current = doc;
    if (dirty) current = (await save()) ?? null;
    if (!current) return;
    const verb = action === "post" ? "Post" : "Issue";
    const consequence =
      action === "post"
        ? docType === "sales_invoice"
          ? "It gets a number, reduces stock and goes on the customer's account. It can't be edited after."
          : "It gets a number and updates stock and balances. It can't be edited after."
        : "It gets a number and can be sent to the other party.";
    if (!window.confirm(`${verb} this ${meta.label.toLowerCase()}? ${consequence}`)) return;
    const done = await run(() => post<Doc>(`/documents/${current!.id}/${action}`, action === "post" ? {} : undefined));
    if (done) setDoc(done);
  }

  async function overridePost() {
    if (!doc || !window.confirm("Post anyway, above the customer's credit limit?")) return;
    const done = await run(() => post<Doc>(`/documents/${doc.id}/post`, { override_credit_limit: true }));
    if (done) setDoc(done);
  }

  async function convert(to: DocType) {
    if (!doc) return;
    const child = await run(() => post<Doc>(`/documents/${doc.id}/convert`, { to }));
    if (child) router.push(`/dashboard/documents/${child.id}`);
  }

  async function remove() {
    if (!doc || !window.confirm("Delete this draft?")) return;
    const ok = await run(async () => (await del(`/documents/${doc.id}`), true));
    if (ok) router.push(`/dashboard/${meta.side}`);
  }

  async function cancel() {
    if (!doc || !window.confirm(`Cancel ${doc.number}?`)) return;
    const done = await run(() => post<Doc>(`/documents/${doc.id}/cancel`));
    if (done) setDoc(done);
  }

  const acts = doc?.allowed_actions ?? [];
  const convertTo = acts.find((a) => a.startsWith("convert:"))?.split(":")[1] as DocType | undefined;
  const lockedPrices = LOCKED_PRICE_TYPES.includes(docType);
  const showAmounts = doc && !dirty;
  const creditLimitHit = error?.includes("credit limit") && (me?.role === "owner" || me?.role === "accountant");

  return (
    <div className="max-w-6xl space-y-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <Link href={`/dashboard/${meta.side}`} className="text-sm text-slate-500 hover:underline">
            ← {meta.side === "sales" ? "Sales" : "Purchases"}
          </Link>
          <h1 className="mt-1 flex items-center gap-3 text-2xl font-semibold">
            {meta.label} {doc?.number ?? (doc ? "(draft)" : "(new)")}
            {doc && <StatusBadge status={doc.status} />}
            {doc && <FbrBadge status={doc.fbr_status} />}
          </h1>
          {doc?.source && (
            <p className="mt-1 text-sm text-slate-600">
              From{" "}
              <Link className="font-mono text-emerald-800 hover:underline" href={`/dashboard/documents/${doc.source.id}`}>
                {doc.source.number}
              </Link>
            </p>
          )}
        </div>
        <div className="flex flex-wrap justify-end gap-2">
          {editable && (
            <Button variant="ghost" disabled={busy || !dirty} onClick={save}>
              {dirty ? "Save draft" : "Saved"}
            </Button>
          )}
          {(!doc || acts.includes("issue")) && ["quotation", "sales_order", "purchase_order"].includes(docType) && (
            <Button disabled={busy} onClick={() => finalise("issue")}>
              Issue
            </Button>
          )}
          {(!doc || acts.includes("post")) && !["quotation", "sales_order", "purchase_order"].includes(docType) && (
            <Button disabled={busy} onClick={() => finalise("post")}>
              Post
            </Button>
          )}
          {convertTo && (
            <Button disabled={busy} onClick={() => convert(convertTo)}>
              Create {DOC[convertTo].label.toLowerCase()}
            </Button>
          )}
          {acts.includes("pay") && doc && (
            <Link href={`/dashboard/payments?party=${doc.party_id}&direction=${docType === "sales_invoice" ? "in" : "out"}`}>
              <Button variant="ghost">Record {docType === "sales_invoice" ? "receipt" : "payment"}</Button>
            </Link>
          )}
          {doc?.number && (
            <Link href={`/print/${doc.id}`} target="_blank">
              <Button variant="ghost">Print</Button>
            </Link>
          )}
          {acts.includes("cancel") && (
            <Button variant="danger" disabled={busy} onClick={cancel}>
              Cancel
            </Button>
          )}
          {acts.includes("delete") && (
            <Button variant="danger" disabled={busy} onClick={remove}>
              Delete
            </Button>
          )}
        </div>
      </div>

      {error && (
        <Alert>
          {error}
          {creditLimitHit && (
            <button className="ml-2 font-medium underline" onClick={overridePost}>
              Post anyway
            </button>
          )}
        </Alert>
      )}

      <Card>
        <div className="grid grid-cols-3 gap-4">
          <Select
            label={meta.side === "sales" ? "Customer" : "Supplier"}
            value={partyId}
            disabled={!editable || !!doc?.source_id}
            onChange={(e) => {
              setPartyId(e.target.value);
              touch();
            }}
          >
            <option value="">Select…</option>
            {parties.map((p) => (
              <option key={p.id} value={p.id}>
                {p.code}: {p.name}
                {p.registration_type === "registered" ? "" : " (unregistered)"}
              </option>
            ))}
            {doc && !parties.some((p) => p.id === doc.party_id) && <option value={doc.party_id}>{doc.party_name}</option>}
          </Select>
          <Field label="Date" type="date" value={docDate} disabled={!editable} onChange={(e) => (setDocDate(e.target.value), touch())} />
          <Field
            label={docType === "quotation" ? "Valid until" : "Due date"}
            type="date"
            value={dueDate}
            disabled={!editable}
            onChange={(e) => (setDueDate(e.target.value), touch())}
            hint={editable && ["sales_invoice", "purchase_bill"].includes(docType) ? "Blank = from payment terms" : undefined}
          />
          {(meta.stock || docType === "sales_order" || docType === "purchase_order") && (
            <Select label="Warehouse" value={warehouseId} disabled={!editable} onChange={(e) => (setWarehouseId(e.target.value), touch())}>
              {warehouses.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.code}: {w.name}
                </option>
              ))}
            </Select>
          )}
          <Field
            label={meta.side === "sales" ? "Customer reference / PO" : "Supplier invoice no."}
            value={reference}
            disabled={!editable}
            maxLength={64}
            onChange={(e) => (setReference(e.target.value), touch())}
          />
        </div>
        {doc && doc.status !== "draft" && doc.party_registration_type && (
          <p className="mt-3 text-xs text-slate-500">
            Issued to {doc.party_name} · {doc.party_registration_type}
            {doc.party_ntn && ` · NTN ${doc.party_ntn}`}
            {doc.party_cnic && ` · CNIC ${doc.party_cnic}`}
            {doc.party_strn && ` · STRN ${doc.party_strn}`}
          </p>
        )}
      </Card>

      <Card title="Lines">
        <table className="w-full text-sm [&_td]:pr-2 [&_th]:pr-2">
          <thead className="text-left text-xs text-slate-500 uppercase">
            <tr>
              <th className="pb-2">Product</th>
              <th className="w-24 pb-2 text-right">Qty</th>
              <th className="w-28 pb-2 text-right">Unit price</th>
              <th className="w-24 pb-2 text-right">Discount</th>
              <th className="w-20 pb-2 text-right">Tax %</th>
              {showAmounts && (
                <>
                  <th className="pb-2 text-right">Excl. tax</th>
                  <th className="pb-2 text-right">Sales tax</th>
                  {meta.side === "sales" && <th className="pb-2 text-right">Further</th>}
                  <th className="pb-2 text-right">Total</th>
                </>
              )}
              {editable && <th className="w-6" />}
            </tr>
          </thead>
          <tbody>
            {lines.map((l, i) => {
              const saved = showAmounts ? doc!.lines[i] : undefined;
              const fromSource = !!l.source_line_id;
              const inputCls = "w-full rounded-md border border-slate-300 px-2 py-1.5 text-right disabled:border-transparent disabled:bg-transparent";
              return (
                <tr key={i} className="align-top">
                  <td className="py-1">
                    {editable && !fromSource ? (
                      <select
                        aria-label={`Product line ${i + 1}`}
                        value={l.product_id}
                        onChange={(e) => setLine(i, { product_id: e.target.value })}
                        className="w-full rounded-md border border-slate-300 bg-white px-2 py-1.5"
                      >
                        <option value="">Select…</option>
                        {products.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.sku}: {p.name}
                          </option>
                        ))}
                      </select>
                    ) : (
                      <div className="py-1.5">
                        <span className="font-mono text-xs">{byId[l.product_id]?.sku}</span> {saved?.description ?? byId[l.product_id]?.name}
                        {saved?.hs_code && <span className="ml-2 font-mono text-xs text-slate-500">HS {saved.hs_code}</span>}
                        {saved && Number(saved.fulfilled_qty) > 0 && (
                          <span className="ml-2 text-xs text-amber-700">
                            {fmt.qty(saved.fulfilled_qty)} {docType === "sales_invoice" ? "credited" : docType === "goods_receipt" ? "billed" : "done"}
                          </span>
                        )}
                      </div>
                    )}
                  </td>
                  <td className="py-1">
                    <input aria-label={`Qty line ${i + 1}`} type="number" step="0.001" min="0.001" disabled={!editable} value={l.qty} onChange={(e) => setLine(i, { qty: e.target.value })} className={inputCls} />
                  </td>
                  <td className="py-1">
                    <input aria-label={`Unit price line ${i + 1}`} type="number" step="0.01" min="0" disabled={!editable || (lockedPrices && fromSource)} value={l.unit_price} onChange={(e) => setLine(i, { unit_price: e.target.value })} className={inputCls} />
                  </td>
                  <td className="py-1">
                    <input aria-label={`Discount line ${i + 1}`} type="number" step="0.01" min="0" disabled={!editable || (lockedPrices && fromSource)} value={l.discount} placeholder="0" onChange={(e) => setLine(i, { discount: e.target.value })} className={inputCls} />
                  </td>
                  <td className="py-1">
                    <input aria-label={`Tax rate line ${i + 1}`} type="number" step="0.01" min="0" max="100" disabled={!editable || (lockedPrices && fromSource)} value={l.tax_rate} onChange={(e) => setLine(i, { tax_rate: e.target.value })} className={inputCls} />
                  </td>
                  {showAmounts && saved && (
                    <>
                      <td className="py-2.5 text-right tabular-nums">{fmt.money(saved.value_excl_tax)}</td>
                      <td className="py-2.5 text-right tabular-nums">{fmt.money(saved.sales_tax)}</td>
                      {meta.side === "sales" && <td className="py-2.5 text-right tabular-nums">{fmt.money(saved.further_tax)}</td>}
                      <td className="py-2.5 text-right font-medium tabular-nums">{fmt.money(saved.line_total)}</td>
                    </>
                  )}
                  {editable && (
                    <td className="py-2">
                      {lines.length > 1 && (
                        <button aria-label="Remove line" className="text-slate-400 hover:text-red-700" onClick={() => (setLines((ls) => ls.filter((_, j) => j !== i)), touch())}>
                          ×
                        </button>
                      )}
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
        {editable && !doc?.source_id && (
          <Button variant="ghost" className="mt-2" onClick={() => (setLines((ls) => [...ls, { product_id: "", qty: "1", unit_price: "", discount: "", tax_rate: "", source_line_id: null }]), touch())}>
            + Add line
          </Button>
        )}
        <div className="mt-4 flex items-end justify-between gap-6">
          <div className="flex-1">
            {editable ? (
              <TextArea label="Notes" value={notes} onChange={(e) => (setNotes(e.target.value), touch())} />
            ) : (
              doc?.notes && <p className="text-sm text-slate-600">{doc.notes}</p>
            )}
          </div>
          {showAmounts ? (
            <dl className="grid w-72 grid-cols-2 gap-y-1 text-sm">
              <dt className="text-slate-600">Value excl. tax</dt>
              <dd className="text-right tabular-nums">{fmt.money(doc!.subtotal)}</dd>
              <dt className="text-slate-600">Sales tax</dt>
              <dd className="text-right tabular-nums">{fmt.money(doc!.sales_tax_total)}</dd>
              {Number(doc!.further_tax_total) > 0 && (
                <>
                  <dt className="text-slate-600">Further tax</dt>
                  <dd className="text-right tabular-nums">{fmt.money(doc!.further_tax_total)}</dd>
                </>
              )}
              <dt className="border-t border-slate-200 pt-1 font-semibold">Total (PKR)</dt>
              <dd className="border-t border-slate-200 pt-1 text-right font-semibold tabular-nums">{fmt.money(doc!.total)}</dd>
              {Number(doc!.amount_settled) > 0 && (
                <>
                  <dt className="text-slate-600">{docType === "credit_note" ? "Applied" : "Paid"}</dt>
                  <dd className="text-right tabular-nums">{fmt.money(doc!.amount_settled)}</dd>
                  <dt className="font-medium">Outstanding</dt>
                  <dd className="text-right font-medium tabular-nums">{fmt.money(doc!.outstanding)}</dd>
                </>
              )}
            </dl>
          ) : (
            <p className={cx("w-72 text-right text-sm", "text-slate-500")}>Save to calculate tax and totals.</p>
          )}
        </div>
      </Card>

      {doc && docType === "sales_invoice" && doc.status === "draft" && !dirty && <RiskPanel docId={doc.id} version={doc.lines.map((l) => l.line_total).join()} />}

      {doc && docType === "sales_invoice" && fbrEnabled && <FbrPanel doc={doc} onChange={setDoc} />}

      {doc && doc.children.length > 0 && (
        <Card title="Follow-on documents">
          <ul className="space-y-1 text-sm">
            {doc.children.map((c) => (
              <li key={c.id} className="flex items-center gap-3">
                <Link className="font-mono text-emerald-800 hover:underline" href={`/dashboard/documents/${c.id}`}>
                  {c.number ?? "Draft"}
                </Link>
                <span>{DOC[c.doc_type].label}</span>
                <StatusBadge status={c.status} />
                <span className="ml-auto tabular-nums">{fmt.money(c.total)}</span>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
