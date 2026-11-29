"use client";

import { useState } from "react";
import { Alert, Button, Card, errorText, Field, Select } from "@/components/ui";
import { patch } from "@/lib/api";
import { can, useAuth } from "@/lib/auth";

const PROVINCES = ["Sindh", "Punjab", "Khyber Pakhtunkhwa", "Balochistan", "Islamabad Capital Territory", "Gilgit-Baltistan", "Azad Jammu and Kashmir"];

export default function SettingsPage() {
  const { me, reload } = useAuth();
  const editable = can.editBusiness(me);
  const [msg, setMsg] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  if (!me) return null;

  async function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const val = (k: string) => String(f.get(k) ?? "").trim() || null;
    setBusy(true);
    setMsg(null);
    try {
      await patch("/tenants/current", {
        name: val("name"),
        ntn: val("ntn"),
        strn: val("strn"),
        province: val("province"),
        address: val("address"),
        further_tax_rate: val("further_tax_rate") ?? undefined,
      });
      await reload();
      setMsg({ tone: "ok", text: "Saved" });
    } catch (err) {
      setMsg({ tone: "error", text: errorText(err) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="max-w-xl space-y-6">
      <h1 className="text-2xl font-semibold">Business settings</h1>
      <Card title="Business profile">
        <form onSubmit={onSubmit} className="space-y-4">
          {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
          {!editable && <Alert>Only owners can change these.</Alert>}
          <fieldset disabled={!editable} className="space-y-4">
            <Field label="Business name" name="name" defaultValue={me.tenant.name} required minLength={2} />
            <Field label="NTN" name="ntn" defaultValue={me.tenant.ntn ?? ""} hint="National Tax Number, used on FBR invoices" />
            <Field label="STRN" name="strn" defaultValue={me.tenant.strn ?? ""} hint="Sales Tax Registration Number" />
            <Field label="Address" name="address" defaultValue={me.tenant.address ?? ""} hint="Printed on invoices" />
            <Field
              label="Further tax on unregistered buyers (%)"
              name="further_tax_rate"
              type="number"
              step="0.01"
              min="0"
              max="100"
              defaultValue={me.tenant.further_tax_rate}
              hint="Sales Tax Act s.3(1A). Update if the Finance Act changes it."
            />
            <Select label="Province" name="province" defaultValue={me.tenant.province ?? ""}>
              <option value="">Select…</option>
              {PROVINCES.map((p) => (
                <option key={p}>{p}</option>
              ))}
            </Select>
          </fieldset>
          {editable && (
            <Button type="submit" disabled={busy}>
              {busy ? "Saving…" : "Save"}
            </Button>
          )}
        </form>
      </Card>
    </div>
  );
}
