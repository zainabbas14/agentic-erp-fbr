"use client";

import { useCallback, useEffect, useState } from "react";
import { Check, ImportDialog, Modal, SearchBox, TextArea, useDebounced, useMeta } from "@/components/kit";
import { Alert, Button, Card, cx, errorText, Field, Select } from "@/components/ui";
import { api, blankToNull, compact, del, Listing, Party, patch, post } from "@/lib/api";
import { can, useAuth } from "@/lib/auth";

type Tab = "customer" | "supplier" | "all";

function PartyForm({ party, defaultTab, onSaved }: { party: Party | null; defaultTab: Tab; onSaved: () => void }) {
  const meta = useMeta();
  const [registered, setRegistered] = useState(party?.registration_type === "registered");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const text = ["code", "name", "ntn", "cnic", "strn", "province", "address", "phone", "whatsapp", "email", "credit_limit", "payment_terms_days"];
    const body = {
      ...Object.fromEntries(text.map((k) => [k, String(f.get(k) ?? "").trim()])),
      registration_type: registered ? "registered" : "unregistered",
      is_customer: f.get("is_customer") === "on",
      is_supplier: f.get("is_supplier") === "on",
      is_active: f.get("is_active") === "on",
    };
    setBusy(true);
    setError(null);
    try {
      if (party) await patch(`/parties/${party.id}`, blankToNull(body));
      else await post("/parties", compact(body));
      onSaved();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={onSubmit} className="space-y-4">
      {error && <Alert>{error}</Alert>}
      <div className="flex gap-6">
        <Check label="Customer" name="is_customer" defaultChecked={party ? party.is_customer : defaultTab !== "supplier"} />
        <Check label="Supplier" name="is_supplier" defaultChecked={party ? party.is_supplier : defaultTab === "supplier"} />
        <Check label="Active" name="is_active" defaultChecked={party?.is_active ?? true} />
      </div>
      <div className="grid grid-cols-2 gap-4">
        <Field label="Code" name="code" defaultValue={party?.code} required maxLength={32} placeholder="C001" />
        <Field label="Name" name="name" defaultValue={party?.name} required />
      </div>
      <fieldset className="space-y-3 rounded-md border border-slate-200 p-4">
        <legend className="px-1 text-sm font-medium">Tax registration</legend>
        <Check label="Registered for sales tax" checked={registered} onChange={(e) => setRegistered(e.target.checked)} />
        <div className="grid grid-cols-3 gap-4">
          <Field label={registered ? "NTN (or CNIC)" : "NTN"} name="ntn" defaultValue={party?.ntn ?? ""} placeholder="1234567-8" />
          <Field label="CNIC" name="cnic" defaultValue={party?.cnic ?? ""} placeholder="42101-1234567-1" />
          <Field label="STRN" name="strn" defaultValue={party?.strn ?? ""} placeholder="13 digits" />
        </div>
        <Select label="Province" name="province" defaultValue={party?.province ?? ""}>
          <option value="">Select…</option>
          {meta?.provinces.map((p) => <option key={p}>{p}</option>)}
        </Select>
      </fieldset>
      <div className="grid grid-cols-3 gap-4">
        <Field label="Phone" name="phone" defaultValue={party?.phone ?? ""} placeholder="03001234567" />
        <Field label="WhatsApp" name="whatsapp" defaultValue={party?.whatsapp ?? ""} placeholder="03001234567" hint="Used by the WhatsApp agent (M4)" />
        <Field label="Email" name="email" type="email" defaultValue={party?.email ?? ""} />
        <Field label="Credit limit (PKR)" name="credit_limit" type="number" min="0" step="0.01" defaultValue={party?.credit_limit ?? ""} />
        <Field label="Payment terms (days)" name="payment_terms_days" type="number" min="0" max="365" defaultValue={party?.payment_terms_days ?? 0} />
      </div>
      <TextArea label="Address" name="address" defaultValue={party?.address ?? ""} />
      <Button type="submit" disabled={busy}>
        {busy ? "Saving…" : party ? "Save changes" : "Create"}
      </Button>
    </form>
  );
}

export default function PartiesPage() {
  const { me } = useAuth();
  const editable = can.writeParties(me);
  const [tab, setTab] = useState<Tab>("customer");
  const [q, setQ] = useState("");
  const query = useDebounced(q);
  const [data, setData] = useState<Listing<Party>>({ items: [], total: 0 });
  const [editing, setEditing] = useState<Party | null | "new">(null);
  const [importing, setImporting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const params = new URLSearchParams({ limit: "200" });
    if (tab !== "all") params.set("type", tab);
    if (query) params.set("q", query);
    try {
      setData(await api<Listing<Party>>(`/parties?${params}`));
    } catch (e) {
      setError(errorText(e));
    }
  }, [tab, query]);

  useEffect(() => {
    load();
  }, [load]);

  async function remove(p: Party) {
    if (!window.confirm(`Delete ${p.name}?`)) return;
    try {
      await del(`/parties/${p.id}`);
      await load();
    } catch (e) {
      setError(errorText(e));
    }
  }

  return (
    <div className="max-w-6xl space-y-6">
      <div className="flex items-end justify-between">
        <h1 className="text-2xl font-semibold">Customers &amp; suppliers</h1>
        {editable && (
          <div className="flex gap-2">
            <Button variant="ghost" onClick={() => setImporting(true)}>
              Import CSV
            </Button>
            <Button onClick={() => setEditing("new")}>New {tab === "supplier" ? "supplier" : "customer"}</Button>
          </div>
        )}
      </div>
      {error && <Alert>{error}</Alert>}
      <Card
        title={`${data.total} record(s)`}
        actions={
          <div className="flex items-center gap-3">
            <div className="flex rounded-md border border-slate-300 text-sm">
              {(["customer", "supplier", "all"] as Tab[]).map((t) => (
                <button
                  key={t}
                  onClick={() => setTab(t)}
                  className={cx("px-3 py-1.5 capitalize", tab === t ? "bg-emerald-700 text-white" : "text-slate-700 hover:bg-slate-50")}
                >
                  {t === "all" ? "All" : `${t}s`}
                </button>
              ))}
            </div>
            <SearchBox value={q} onChange={setQ} placeholder="Code, name, NTN or phone" />
          </div>
        }
      >
        <table className="w-full text-sm [&_td]:pr-3 [&_th]:pr-3">
          <thead className="text-left text-xs text-slate-500 uppercase">
            <tr>
              <th className="pb-2">Code</th>
              <th className="pb-2">Name</th>
              <th className="pb-2">Type</th>
              <th className="pb-2">Tax status</th>
              <th className="pb-2">NTN / CNIC</th>
              <th className="pb-2">WhatsApp</th>
              <th />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {data.items.map((p) => (
              <tr key={p.id} className={cx(!p.is_active && "text-slate-400")}>
                <td className="py-2 font-mono text-xs">{p.code}</td>
                <td className="py-2 font-medium">{p.name}</td>
                <td className="py-2">{[p.is_customer && "Customer", p.is_supplier && "Supplier"].filter(Boolean).join(" + ")}</td>
                <td className="py-2">
                  {p.registration_type === "registered" ? (
                    <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-xs text-emerald-900">Registered</span>
                  ) : (
                    <span className="text-xs text-slate-500">Unregistered</span>
                  )}
                </td>
                <td className="py-2 font-mono text-xs">{p.ntn ?? p.cnic ?? "—"}</td>
                <td className="py-2 font-mono text-xs">{p.whatsapp ?? "—"}</td>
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
                <td colSpan={7} className="py-8 text-center text-slate-500">
                  Nothing here yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </Card>

      <Modal title={editing === "new" ? "New customer / supplier" : `Edit ${editing && editing.name}`} open={editing !== null} onClose={() => setEditing(null)}>
        <PartyForm
          party={editing === "new" ? null : editing}
          defaultTab={tab}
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
        endpoint="/parties/import"
        noun="customers & suppliers"
        template={{
          file: "parties-template.csv",
          header: ["code", "name", "is_customer", "is_supplier", "registration_type", "ntn", "cnic", "strn", "province", "phone", "whatsapp", "email", "credit_limit", "payment_terms_days", "address"],
          example: ["C001", "Ali General Store", "yes", "no", "unregistered", "", "", "", "Sindh", "03001234567", "03001234567", "", "50000", "15", "Saddar, Karachi"],
        }}
      />
    </div>
  );
}
