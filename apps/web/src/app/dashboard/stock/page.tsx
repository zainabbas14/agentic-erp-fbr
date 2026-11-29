"use client";

import { useCallback, useEffect, useState } from "react";
import { Check, Modal, TextArea } from "@/components/kit";
import { Alert, Button, Card, cx, errorText, Select } from "@/components/ui";
import { api, fmt, Listing, Movement, MovementKind, post, Product, StockLevel, Warehouse } from "@/lib/api";
import { can, useAuth } from "@/lib/auth";

type PostKind = "opening" | "receipt" | "issue" | "adjustment" | "transfer";

const KIND_LABEL: Record<MovementKind, string> = {
  opening: "Opening",
  receipt: "Receipt",
  issue: "Issue",
  adjustment: "Adjustment",
  transfer_in: "Transfer in",
  transfer_out: "Transfer out",
};

const ACTIONS: { kind: PostKind; label: string; help: string }[] = [
  { kind: "receipt", label: "Receive stock", help: "Goods in from a supplier. Enter the cost per unit." },
  { kind: "issue", label: "Issue stock", help: "Goods out (until sales invoices do this automatically in M2)." },
  { kind: "adjustment", label: "Adjust", help: "Fix a count: positive adds, negative removes. A reason is required." },
  { kind: "transfer", label: "Transfer", help: "Move stock between warehouses at its current average cost." },
  { kind: "opening", label: "Opening stock", help: "What you already hold when you start using the system." },
];

interface LineState {
  product_id: string;
  qty: string;
  unit_cost: string;
}

function StockForm({
  kind,
  products,
  warehouses,
  onDone,
}: {
  kind: PostKind;
  products: Product[];
  warehouses: Warehouse[];
  onDone: () => void;
}) {
  const active = warehouses.filter((w) => w.is_active);
  const def = active.find((w) => w.is_default)?.id ?? active[0]?.id ?? "";
  const [wh, setWh] = useState(def);
  const [to, setTo] = useState(active.find((w) => w.id !== def)?.id ?? "");
  // Warehouses may still be loading when the form opens; pick defaults once they arrive.
  useEffect(() => {
    if (!wh && def) setWh(def);
    if (!to && active.length > 1) setTo(active.find((w) => w.id !== (wh || def))?.id ?? "");
  }, [def, wh, to, active]);
  const [lines, setLines] = useState<LineState[]>([{ product_id: "", qty: "", unit_cost: "" }]);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const needsCost = kind === "receipt" || kind === "opening";
  const byId = Object.fromEntries(products.map((p) => [p.id, p]));

  const setLine = (i: number, patch: Partial<LineState>) =>
    setLines((ls) =>
      ls.map((l, j) => {
        if (j !== i) return l;
        const next = { ...l, ...patch };
        // Pre-fill cost from the product's purchase price when picking an item.
        if (patch.product_id && needsCost && !l.unit_cost) next.unit_cost = byId[patch.product_id]?.purchase_price ?? "";
        return next;
      }),
    );

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const clean = lines
      .filter((l) => l.product_id && l.qty)
      .map((l) => ({ product_id: l.product_id, qty: l.qty, ...(needsCost && l.unit_cost ? { unit_cost: l.unit_cost } : {}) }));
    if (!clean.length) return setError("Add at least one line");
    setBusy(true);
    setError(null);
    try {
      if (kind === "transfer") await post("/stock/transfers", { from_warehouse_id: wh, to_warehouse_id: to, lines: clean, note: note || undefined });
      else await post("/stock/movements", { kind, warehouse_id: wh || undefined, lines: clean, note: note || undefined });
      onDone();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <p className="text-sm text-slate-600">{ACTIONS.find((a) => a.kind === kind)?.help}</p>
      {error && <Alert>{error}</Alert>}
      <div className="grid grid-cols-2 gap-4">
        <Select label={kind === "transfer" ? "From" : "Warehouse"} value={wh} onChange={(e) => setWh(e.target.value)}>
          {active.map((w) => (
            <option key={w.id} value={w.id}>
              {w.code}: {w.name}
            </option>
          ))}
        </Select>
        {kind === "transfer" && (
          <Select label="To" value={to} onChange={(e) => setTo(e.target.value)}>
            {active
              .filter((w) => w.id !== wh)
              .map((w) => (
                <option key={w.id} value={w.id}>
                  {w.code}: {w.name}
                </option>
              ))}
          </Select>
        )}
      </div>
      <table className="w-full text-sm [&_td]:pr-3 [&_th]:pr-3">
        <thead className="text-left text-xs text-slate-500 uppercase">
          <tr>
            <th className="pb-1">Product</th>
            <th className="w-32 pb-1">Qty{kind === "adjustment" && " (±)"}</th>
            {needsCost && <th className="w-36 pb-1">Unit cost</th>}
            <th className="w-8" />
          </tr>
        </thead>
        <tbody>
          {lines.map((l, i) => (
            <tr key={i}>
              <td className="pr-2 pb-2">
                <select
                  aria-label={`Product line ${i + 1}`}
                  value={l.product_id}
                  onChange={(e) => setLine(i, { product_id: e.target.value })}
                  className="w-full rounded-md border border-slate-300 bg-white px-2 py-1.5"
                >
                  <option value="">Select…</option>
                  {products.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.sku}: {p.name} ({fmt.qty(p.on_hand)} {p.uom})
                    </option>
                  ))}
                </select>
              </td>
              <td className="pr-2 pb-2">
                <input
                  aria-label={`Quantity line ${i + 1}`}
                  type="number"
                  step="0.001"
                  min={kind === "adjustment" ? undefined : "0.001"}
                  value={l.qty}
                  onChange={(e) => setLine(i, { qty: e.target.value })}
                  className="w-full rounded-md border border-slate-300 px-2 py-1.5"
                />
              </td>
              {needsCost && (
                <td className="pr-2 pb-2">
                  <input
                    aria-label={`Unit cost line ${i + 1}`}
                    type="number"
                    step="0.0001"
                    min="0"
                    required={!!l.product_id}
                    value={l.unit_cost}
                    onChange={(e) => setLine(i, { unit_cost: e.target.value })}
                    className="w-full rounded-md border border-slate-300 px-2 py-1.5"
                  />
                </td>
              )}
              <td className="pb-2">
                {lines.length > 1 && (
                  <button type="button" aria-label="Remove line" onClick={() => setLines((ls) => ls.filter((_, j) => j !== i))} className="text-slate-400 hover:text-red-700">
                    ×
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <Button type="button" variant="ghost" onClick={() => setLines((ls) => [...ls, { product_id: "", qty: "", unit_cost: "" }])}>
        + Add line
      </Button>
      <TextArea label={kind === "adjustment" ? "Reason (required)" : "Note"} value={note} onChange={(e) => setNote(e.target.value)} required={kind === "adjustment"} />
      <Button type="submit" disabled={busy}>
        {busy ? "Posting…" : "Post"}
      </Button>
    </form>
  );
}

export default function StockPage() {
  const { me } = useAuth();
  const editable = can.writeStock(me);
  const [warehouses, setWarehouses] = useState<Warehouse[]>([]);
  const [products, setProducts] = useState<Product[]>([]);
  const [levels, setLevels] = useState<StockLevel[]>([]);
  const [moves, setMoves] = useState<Movement[]>([]);
  const [wh, setWh] = useState("");
  const [lowOnly, setLowOnly] = useState(false);
  const [action, setAction] = useState<PostKind | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const params = new URLSearchParams();
    if (wh) params.set("warehouse_id", wh);
    if (lowOnly) params.set("low_only", "true");
    try {
      const [w, p, l, m] = await Promise.all([
        api<Warehouse[]>("/warehouses"),
        api<Listing<Product>>("/products?limit=200&active=true"),
        api<StockLevel[]>(`/stock/levels?${params}`),
        api<{ items: Movement[] }>(`/stock/movements?limit=30${wh ? `&warehouse_id=${wh}` : ""}`),
      ]);
      setWarehouses(w);
      setProducts(p.items.filter((x) => x.track_inventory));
      setLevels(l);
      setMoves(m.items);
    } catch (e) {
      setError(errorText(e));
    }
  }, [wh, lowOnly]);

  useEffect(() => {
    load();
  }, [load]);

  const total = levels.reduce((s, l) => s + Number(l.value ?? 0), 0);

  return (
    <div className="max-w-6xl space-y-6">
      <div className="flex items-end justify-between">
        <div>
          <h1 className="text-2xl font-semibold">Stock</h1>
          <p className="text-sm text-slate-600">Stock value: PKR {fmt.money(String(total))} (weighted average cost)</p>
        </div>
        {editable && (
          <div className="flex flex-wrap justify-end gap-2">
            {ACTIONS.map((a) => (
              <Button key={a.kind} variant={a.kind === "receipt" ? "primary" : "ghost"} onClick={() => setAction(a.kind)} disabled={a.kind === "transfer" && warehouses.filter((w) => w.is_active).length < 2}>
                {a.label}
              </Button>
            ))}
          </div>
        )}
      </div>
      {error && <Alert>{error}</Alert>}

      <Card
        title="Stock on hand"
        actions={
          <div className="flex items-center gap-4">
            <Check label="Low stock only" checked={lowOnly} onChange={(e) => setLowOnly(e.target.checked)} />
            <select aria-label="Warehouse filter" value={wh} onChange={(e) => setWh(e.target.value)} className="rounded-md border border-slate-300 px-2 py-1.5 text-sm">
              <option value="">All warehouses</option>
              {warehouses.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.code}
                </option>
              ))}
            </select>
          </div>
        }
      >
        <table className="w-full text-sm [&_td]:pr-3 [&_th]:pr-3">
          <thead className="text-left text-xs text-slate-500 uppercase">
            <tr>
              <th className="pb-2">SKU</th>
              <th className="pb-2">Product</th>
              <th className="pb-2">Warehouse</th>
              <th className="pb-2 text-right">Qty</th>
              <th className="pb-2 text-right">Avg cost</th>
              <th className="pb-2 text-right">Value</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {levels.map((l) => (
              <tr key={`${l.product_id}-${l.warehouse_id}`}>
                <td className="py-2 font-mono text-xs">{l.sku}</td>
                <td className="py-2 font-medium">
                  {l.name}
                  {l.low && <span className="ml-2 rounded bg-amber-100 px-1.5 py-0.5 text-xs text-amber-900">low</span>}
                </td>
                <td className="py-2 font-mono text-xs">{l.warehouse_code}</td>
                <td className="py-2 text-right tabular-nums">
                  {fmt.qty(l.qty)} <span className="text-xs text-slate-500">{l.uom}</span>
                </td>
                <td className="py-2 text-right tabular-nums">{fmt.money(l.avg_cost)}</td>
                <td className="py-2 text-right tabular-nums">{fmt.money(l.value)}</td>
              </tr>
            ))}
            {levels.length === 0 && (
              <tr>
                <td colSpan={6} className="py-8 text-center text-slate-500">
                  {lowOnly ? "Nothing is below its reorder level." : "No stock yet. Start with Opening stock or Receive stock."}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </Card>

      <Card title="Recent movements">
        <table className="w-full text-sm [&_td]:pr-3 [&_th]:pr-3">
          <thead className="text-left text-xs text-slate-500 uppercase">
            <tr>
              <th className="pb-2">When</th>
              <th className="pb-2">Type</th>
              <th className="pb-2">Product</th>
              <th className="pb-2">Warehouse</th>
              <th className="pb-2 text-right">Qty</th>
              <th className="pb-2 text-right">Unit cost</th>
              <th className="pb-2">Note</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {moves.map((m) => (
              <tr key={m.id}>
                <td className="py-2 whitespace-nowrap text-slate-600">{new Date(m.created_at).toLocaleString()}</td>
                <td className="py-2">{KIND_LABEL[m.kind]}</td>
                <td className="py-2">
                  <span className="font-mono text-xs">{m.sku}</span> {m.product_name}
                </td>
                <td className="py-2 font-mono text-xs">{m.warehouse_code}</td>
                <td className={cx("py-2 text-right tabular-nums", Number(m.qty) < 0 ? "text-red-700" : "text-emerald-800")}>
                  {Number(m.qty) > 0 ? "+" : ""}
                  {fmt.qty(m.qty)}
                </td>
                <td className="py-2 text-right tabular-nums">{fmt.money(m.unit_cost)}</td>
                <td className="py-2 text-slate-600">{m.note ?? ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      <Modal title={ACTIONS.find((a) => a.kind === action)?.label ?? ""} open={action !== null} onClose={() => setAction(null)} wide>
        {action && (
          <StockForm
            kind={action}
            products={products}
            warehouses={warehouses}
            onDone={() => {
              setAction(null);
              load();
            }}
          />
        )}
      </Modal>
    </div>
  );
}
