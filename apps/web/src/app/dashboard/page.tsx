"use client";

import Link from "next/link";
import { Card } from "@/components/ui";
import { useAuth } from "@/lib/auth";

const MILESTONES = [
  { id: "M0", name: "Foundations: auth, roles, multi-tenancy, audit log", done: true },
  { id: "M1", name: "Masters & inventory: products, customers/suppliers, warehouses, stock", done: true },
  { id: "M2", name: "Sales & purchase chains, payments, ledgers, tax registers", done: true },
  { id: "M3", name: "FBR digital invoicing: PRAL submission, retries, QR (mock PRAL locally)", done: true },
  { id: "M4", name: "WhatsApp CRM + agents: order agent, ask your data, risk checks, evals", done: true },
  { id: "M5", name: "Production polish & live demo", done: false },
];

export default function Overview() {
  const { me } = useAuth();
  if (!me) return null;
  const missingTaxIds = !me.tenant.ntn || !me.tenant.strn;

  return (
    <div className="max-w-3xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">{me.tenant.name}</h1>
        <p className="text-sm text-slate-600">Welcome back, {me.user.full_name.split(" ")[0]}.</p>
      </div>

      {missingTaxIds && me.role === "owner" && (
        <Card>
          <p className="text-sm">
            Add your <strong>NTN</strong> and <strong>STRN</strong> in{" "}
            <Link className="font-medium text-emerald-800 underline" href="/dashboard/settings">
              business settings
            </Link>
            . FBR digital invoicing needs them.
          </p>
        </Card>
      )}

      <Card title="Build roadmap">
        <ol className="space-y-2 text-sm">
          {MILESTONES.map((m) => (
            <li key={m.id} className="flex items-center gap-3">
              <span
                className={
                  m.done
                    ? "rounded bg-emerald-100 px-1.5 font-mono text-xs text-emerald-900"
                    : "rounded bg-slate-100 px-1.5 font-mono text-xs text-slate-500"
                }
              >
                {m.id}
              </span>
              <span className={m.done ? "" : "text-slate-500"}>{m.name}</span>
            </li>
          ))}
        </ol>
      </Card>
    </div>
  );
}
