"use client";

import { useEffect, useState } from "react";
import { Check } from "@/components/kit";
import { Alert, Button, Card, errorText, Field, Select } from "@/components/ui";
import { api, patch } from "@/lib/api";
import { can, useAuth } from "@/lib/auth";

interface FbrSettings {
  enabled: boolean;
  environment: "sandbox" | "production";
  token_hint: string | null;
  api_base: string;
  using_mock: boolean;
}

function FbrCard({ editable }: { editable: boolean }) {
  const [s, setS] = useState<FbrSettings | null>(null);
  const [msg, setMsg] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<FbrSettings>("/fbr/settings").then(setS).catch((e) => setMsg({ tone: "error", text: errorText(e) }));
  }, []);
  if (!s) return null;

  async function onSubmit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const f = new FormData(form);
    const token = String(f.get("token") ?? "").trim();
    setBusy(true);
    setMsg(null);
    try {
      const next = await api<FbrSettings>("/fbr/settings", {
        method: "PUT",
        body: JSON.stringify({
          environment: f.get("environment"),
          enabled: f.get("enabled") === "on",
          ...(token ? { token } : {}),
        }),
      });
      setS(next);
      form.reset();
      setMsg({ tone: "ok", text: next.enabled ? "Saved. New invoices will be sent to FBR when posted." : "Saved" });
    } catch (err) {
      setMsg({ tone: "error", text: errorText(err) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="FBR digital invoicing">
      <form onSubmit={onSubmit} className="space-y-4">
        {s.using_mock && (
          <Alert tone="ok">
            Connected to the <strong>local mock PRAL server</strong> ({s.api_base}). Any token starting with <code>mock-</code> works. To go live, set{" "}
            <code>FBR_API_BASE=https://gw.fbr.gov.pk</code> and save your PRAL token here.
          </Alert>
        )}
        {msg && <Alert tone={msg.tone}>{msg.text}</Alert>}
        <fieldset disabled={!editable} className="space-y-4">
          <Check label="Send posted sales invoices to FBR" name="enabled" defaultChecked={s.enabled} />
          <Select label="Environment" name="environment" defaultValue={s.environment}>
            <option value="sandbox">Sandbox (testing)</option>
            <option value="production">Production</option>
          </Select>
          <Field
            label="PRAL API token"
            name="token"
            type="password"
            autoComplete="off"
            placeholder={s.token_hint ? `Saved (${s.token_hint}). Leave blank to keep it.` : "Paste the token from IRIS"}
            hint="Stored encrypted. It is never shown again after saving."
          />
        </fieldset>
        {editable && (
          <Button type="submit" disabled={busy}>
            {busy ? "Saving…" : "Save FBR settings"}
          </Button>
        )}
      </form>
    </Card>
  );
}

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
      <FbrCard editable={editable} />
    </div>
  );
}
