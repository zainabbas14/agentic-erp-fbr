"use client";

import { useCallback, useEffect, useState } from "react";
import { Check, ImportDialog, Modal, SearchBox, TextArea, useDebounced, useMeta } from "@/components/kit";
import { Alert, Button, Card, cx, errorText, Field, Select } from "@/components/ui";
import { api, blankToNull, compact, del, fmt, Listing, patch, post, Product, SaleType } from "@/lib/api";
import { can, useAuth } from "@/lib/auth";

const SALE_TYPE_LABEL: Record<SaleType, string> = {
  standard: "Standard rate",
  reduced: "Reduced rate",
  third_schedule: "Third Schedule (MRP)",
  exempt: "Exempt",
  zero_rated: "Zero-rated",
};

function ProductForm({ product, onSaved }: { product: Product | null; onSaved: () => void }) {
  const meta = useMeta();
  const [saleType, setSaleType] = useState<SaleType>(product?.sale_type ?? "standard");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const body = {
      ...Object.fromEntries(
        ["sku", "name", "description", "hs_code", "uom", "sale_type", "tax_rate", "sale_price", "purchase_price", "retail_price", "reorder_level"].map(
          (k) => [k, String(f.get(k) ?? "").trim()],
        ),
      ),
      track_inventory: f.get("track_inventory") === "on",
      is_active: f.get("is_active") === "on",
    };
    setBusy(true);
    setError(null);
    try {
      // On create, blank optional fields are omitted; on edit, blank means "clear it".
      if (product) await patch(`/products/${product.id}`, blankToNull(body));
      else await post("/products", compact(body));
      onSaved();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  const zeroRate = saleType === "exempt" || saleType === "zero_rated";
  return (
    <form onSubmit={onSubmit} className="space-y-4">
      {error && <Alert>{error}</Alert>}
      <div className="grid grid-cols-2 gap-4">
        <Field label="SKU" name="sku" defaultValue={product?.sku} required maxLength={64} hint="Your item code; stored in capitals" />
        <Field label="Name" name="name" defaultValue={product?.name} required />
        <Field label="HS / PCT code" name="hs_code" defaultValue={product?.hs_code ?? ""} placeholder="1006.3010" hint="8 digits; FBR needs it on invoices" />
        <Select label="Unit of measure" name="uom" defaultValue={product?.uom ?? "Numbers, pieces, units"}>
          {meta?.uoms.map((u) => <option key={u}>{u}</option>)}
        </Select>
        <Select label="Sales tax treatment" name="sale_type" value={saleType} onChange={(e) => setSaleType(e.target.value as SaleType)}>
          {Object.entries(SALE_TYPE_LABEL).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </Select>
        <Field
          label="Tax rate %"
          name="tax_rate"
          type="number"
          step="0.01"
          min="0"
          max="100"
          key={saleType}
          defaultValue={zeroRate ? "0" : (product?.tax_rate ?? "")}
          disabled={zeroRate}
          placeholder={meta?.standard_tax_rate}
          hint={saleType === "standard" ? `Blank = standard ${meta?.standard_tax_rate ?? ""}%` : undefined}
        />
        <Field label="Sale price (PKR, excl. tax)" name="sale_price" type="number" step="0.01" min="0" defaultValue={product?.sale_price} required />
        <Field label="Purchase price (PKR)" name="purchase_price" type="number" step="0.01" min="0" defaultValue={product?.purchase_price ?? ""} />
        {saleType === "third_schedule" && (
          <Field label="Printed retail price (MRP)" name="retail_price" type="number" step="0.01" min="0" defaultValue={product?.retail_price ?? ""} required />
        )}
        <Field label="Reorder level" name="reorder_level" type="number" step="0.001" min="0" defaultValue={product?.reorder_level ?? ""} hint="Flag as low stock at or below this" />
      </div>
      <TextArea label="Description" name="description" defaultValue={product?.description ?? ""} />
      <div className="flex gap-6">
        <Check label="Track stock (untick for services)" name="track_inventory" defaultChecked={product?.track_inventory ?? true} />
        <Check label="Active" name="is_active" defaultChecked={product?.is_active ?? true} />
      </div>
      <Button type="submit" disabled={busy}>
        {busy ? "Saving…" : product ? "Save changes" : "Create product"}
      </Button>
    </form>
  );
}

export default function ProductsPage() {
  const { me } = useAuth();
  const editable = can.writeMasters(me);
  const [q, setQ] = useState("");
  const query = useDebounced(q);
  const [data, setData] = useState<Listing<Product>>({ items: [], total: 0 });
  const [editing, setEditing] = useState<Product | null | "new">(null);
  const [importing, setImporting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await api<Listing<Product>>(`/products?limit=200${query ? `&q=${encodeURIComponent(query)}` : ""}`));
    } catch (e) {
      setError(errorText(e));
    }
  }, [query]);

  useEffect(() => {
    load();
  }, [load]);

  async function remove(p: Product) {
    if (!window.confirm(`Delete ${p.sku}? It will be hidden from lists.`)) return;
    try {
      await del(`/products/${p.id}`);
      await load();
    } catch (e) {
      setError(errorText(e));
    }
  }

  return (
    <div className="max-w-6xl space-y-6">
      <div className="flex items-end justify-between">
        <div>
          <h1 className="text-2xl font-semibold">Products</h1>
          <p className="text-sm text-slate-600">{data.total} item(s)</p>
        </div>
        {editable && (
          <div className="flex gap-2">
            <Button variant="ghost" onClick={() => setImporting(true)}>
              Import CSV
            </Button>
            <Button onClick={() => setEditing("new")}>New product</Button>
          </div>
        )}
      </div>
      {error && <Alert>{error}</Alert>}
      <Card title="Catalogue" actions={<SearchBox value={q} onChange={setQ} placeholder="Search SKU, name or HS code" />}>
        <table className="w-full text-sm [&_td]:pr-3 [&_th]:pr-3">
          <thead className="text-left text-xs text-slate-500 uppercase">
            <tr>
              <th className="pb-2">SKU</th>
              <th className="pb-2">Name</th>
              <th className="pb-2">HS code</th>
              <th className="pb-2">Unit</th>
              <th className="pb-2 text-right">Tax</th>
              <th className="pb-2 text-right">Price</th>
              <th className="pb-2 text-right">On hand</th>
              <th />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {data.items.map((p) => (
              <tr key={p.id} className={cx(!p.is_active && "text-slate-400")}>
                <td className="py-2 font-mono text-xs">{p.sku}</td>
                <td className="py-2 font-medium">{p.name}</td>
                <td className="py-2 font-mono text-xs">{p.hs_code ?? <span className="text-amber-700">missing</span>}</td>
                <td className="py-2">{p.uom}</td>
                <td className="py-2 text-right">{p.sale_type === "standard" || p.sale_type === "reduced" ? `${Number(p.tax_rate)}%` : SALE_TYPE_LABEL[p.sale_type]}</td>
                <td className="py-2 text-right tabular-nums">{fmt.money(p.sale_price)}</td>
                <td className="py-2 text-right tabular-nums">{p.track_inventory ? fmt.qty(p.on_hand) : "—"}</td>
                <td className="py-2 text-right whitespace-nowrap">
                  {editable && (
                    <>
                      <Button variant="ghost" className="px-2 py-1 text-xs" onClick={() => setEditing(p)}>
                        Edit
                      </Button>
                      <Button variant="danger" className="px-2 py-1 text-xs" onClick={() => remove(p)}>
                        Delete
                      </Button>
                    </>
                  )}
                </td>
              </tr>
            ))}
            {data.items.length === 0 && (
              <tr>
                <td colSpan={8} className="py-8 text-center text-slate-500">
                  {query ? "No matches." : "No products yet. Add one or import a CSV."}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </Card>

      <Modal title={editing === "new" ? "New product" : `Edit ${editing && editing.sku}`} open={editing !== null} onClose={() => setEditing(null)}>
        <ProductForm
          product={editing === "new" ? null : editing}
          onSaved={() => {
            setEditing(null);
            load();
          }}
        />
      </Modal>
      <ImportDialog
        open={importing}
        onClose={() => setImporting(false)}
        onDone={load}
        endpoint="/products/import"
        noun="products"
        template={{
          file: "products-template.csv",
          header: ["sku", "name", "hs_code", "uom", "sale_type", "tax_rate", "sale_price", "purchase_price", "retail_price", "track_inventory", "reorder_level", "description"],
          example: ["RICE-5KG", "Basmati rice 5kg", "1006.3010", "KG", "standard", "18", "1850", "1500", "", "yes", "20", ""],
        }}
      />
    </div>
  );
}
