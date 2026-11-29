"use client";

import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, cx, errorText, Field } from "@/components/ui";
import { api, compact, patch, post, Warehouse } from "@/lib/api";
import { can, useAuth } from "@/lib/auth";

export default function WarehousesPage() {
  const { me } = useAuth();
  const editable = can.writeMasters(me);
  const [rows, setRows] = useState<Warehouse[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setRows(await api<Warehouse[]>("/warehouses"));
    } catch (e) {
      setError(errorText(e));
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  async function run(fn: () => Promise<unknown>) {
    setError(null);
    try {
      await fn();
      await load();
    } catch (e) {
      setError(errorText(e));
    }
  }

  async function onCreate(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const f = new FormData(form);
    await run(async () => {
      await post("/warehouses", compact({ code: f.get("code"), name: f.get("name"), address: f.get("address") }));
      form.reset();
    });
  }

  return (
    <div className="max-w-4xl space-y-6">
      <h1 className="text-2xl font-semibold">Warehouses</h1>
      {error && <Alert>{error}</Alert>}
      <Card title="Locations">
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-slate-500 uppercase">
            <tr>
              <th className="pb-2">Code</th>
              <th className="pb-2">Name</th>
              <th className="pb-2">Address</th>
              <th />
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {rows.map((w) => (
              <tr key={w.id} className={cx(!w.is_active && "text-slate-400")}>
                <td className="py-2 font-mono text-xs">
                  {w.code}
                  {w.is_default && <span className="ml-2 rounded bg-emerald-100 px-1.5 py-0.5 font-sans text-emerald-900">default</span>}
                </td>
                <td className="py-2 font-medium">{w.name}</td>
                <td className="py-2 text-slate-600">{w.address ?? "—"}</td>
                <td className="py-2 text-right whitespace-nowrap">
                  {editable && !w.is_default && (
                    <>
                      <Button variant="ghost" className="px-2 py-1 text-xs" onClick={() => run(() => patch(`/warehouses/${w.id}`, { is_default: true }))}>
                        Make default
                      </Button>
                      <Button
                        variant={w.is_active ? "danger" : "ghost"}
                        className="px-2 py-1 text-xs"
                        onClick={() => run(() => patch(`/warehouses/${w.id}`, { is_active: !w.is_active }))}
                      >
                        {w.is_active ? "Deactivate" : "Reactivate"}
                      </Button>
                    </>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
      {editable && (
        <Card title="Add a warehouse">
          <form onSubmit={onCreate} className="grid grid-cols-[8rem_1fr_1fr_auto] items-end gap-3">
            <Field label="Code" name="code" required maxLength={16} placeholder="SHOP" />
            <Field label="Name" name="name" required placeholder="Saddar shop" />
            <Field label="Address" name="address" />
            <Button type="submit">Add</Button>
          </form>
        </Card>
      )}
    </div>
  );
}
