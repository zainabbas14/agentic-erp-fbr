"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Button, cx, RoleBadge } from "@/components/ui";
import { can, useAuth } from "@/lib/auth";

const NAV = [
  { href: "/dashboard", label: "Overview", show: () => true },
  { section: "Inventory" },
  { href: "/dashboard/products", label: "Products", show: () => true },
  { href: "/dashboard/stock", label: "Stock", show: () => true },
  { href: "/dashboard/warehouses", label: "Warehouses", show: () => true },
  { section: "Sales & purchasing" },
  { href: "/dashboard/whatsapp", label: "WhatsApp inbox", show: () => true },
  { href: "/dashboard/sales", label: "Sales", show: () => true },
  { href: "/dashboard/purchases", label: "Purchases", show: () => true },
  { href: "/dashboard/payments", label: "Payments", show: () => true },
  { href: "/dashboard/fbr", label: "FBR submissions", show: () => true },
  { href: "/dashboard/parties", label: "Customers & suppliers", show: () => true },
  { href: "/dashboard/reports", label: "Reports", show: () => true },
  { href: "/dashboard/ask", label: "Ask your data", show: can.finance },
  { section: "Admin" },
  { href: "/dashboard/team", label: "Team", show: () => true },
  { href: "/dashboard/audit", label: "Audit log", show: can.viewAudit },
  { href: "/dashboard/settings", label: "Business settings", show: () => true },
] as const;

function TenantSwitcher() {
  const { me, switchTenant, createTenant } = useAuth();
  const [busy, setBusy] = useState(false);
  if (!me) return null;

  async function onChange(e: React.ChangeEvent<HTMLSelectElement>) {
    const v = e.target.value;
    setBusy(true);
    try {
      if (v === "__new__") {
        const name = window.prompt("Name of the new business");
        if (name && name.trim().length >= 2) await createTenant(name.trim());
      } else if (v !== me!.tenant.id) {
        await switchTenant(v);
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <select
      aria-label="Switch business"
      value={me.tenant.id}
      onChange={onChange}
      disabled={busy}
      className="w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm font-medium"
    >
      {me.tenants.map(({ tenant, role }) => (
        <option key={tenant.id} value={tenant.id}>
          {tenant.name} ({role})
        </option>
      ))}
      {!me.tenant.is_demo && <option value="__new__">+ New business…</option>}
    </select>
  );
}

function DemoBanner({ expires }: { expires: string | null }) {
  const hours = expires ? Math.max(0, Math.round((Date.parse(expires) - Date.now()) / 3_600_000)) : null;
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-amber-200 bg-amber-50 px-8 py-2 text-sm text-amber-950">
      <span>
        <strong>Live demo.</strong> This is your own private sandbox with sample data. Change anything: post
        invoices, send WhatsApp messages from the simulator, ask your data.
        {hours !== null && ` It is deleted in about ${hours} hour${hours === 1 ? "" : "s"}.`}
      </span>
      <Link href="/signup" className="font-medium text-amber-900 underline">
        Create a real account
      </Link>
    </div>
  );
}

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  const { me, loading, logout } = useAuth();
  const router = useRouter();
  const path = usePathname();

  useEffect(() => {
    if (!loading && !me) router.replace("/login");
  }, [loading, me, router]);

  if (loading || !me) {
    return <div className="p-10 text-sm text-slate-500">Loading…</div>;
  }

  return (
    <div className="flex min-h-screen">
      <aside className="flex w-64 shrink-0 flex-col border-r border-slate-200 bg-white">
        <div className="space-y-3 border-b border-slate-200 p-4">
          <p className="font-mono text-sm font-semibold text-emerald-800">agentic-erp-fbr</p>
          <TenantSwitcher />
        </div>
        <nav className="flex-1 space-y-0.5 p-2">
          {NAV.map((n) =>
            "section" in n ? (
              <p key={n.section} className="px-3 pt-4 pb-1 text-xs font-semibold tracking-wide text-slate-400 uppercase">
                {n.section}
              </p>
            ) : !n.show(me) ? null : (
            <Link
              key={n.href}
              href={n.href}
              className={cx(
                "block rounded-md px-3 py-2 text-sm",
                (n.href === "/dashboard" ? path === n.href : path.startsWith(n.href)) ? "bg-emerald-50 font-medium text-emerald-900" : "text-slate-700 hover:bg-slate-50",
              )}
            >
              {n.label}
            </Link>
            ),
          )}
        </nav>
        <div className="space-y-2 border-t border-slate-200 p-4 text-sm">
          <div className="flex items-center justify-between">
            <span className="truncate font-medium">{me.user.full_name}</span>
            <RoleBadge role={me.role} />
          </div>
          <p className="truncate text-xs text-slate-500">{me.user.email}</p>
          <div className="flex gap-1">
            <Button variant="ghost" className="px-2 py-1 text-xs" onClick={() => logout()}>
              Log out
            </Button>
            <Button variant="ghost" className="px-2 py-1 text-xs" onClick={() => logout(true)}>
              Log out everywhere
            </Button>
          </div>
        </div>
      </aside>
      <main className="flex-1 overflow-x-auto">
        {me.tenant.is_demo && <DemoBanner expires={me.tenant.demo_expires_at ?? null} />}
        <div className="p-8">{children}</div>
      </main>
    </div>
  );
}
