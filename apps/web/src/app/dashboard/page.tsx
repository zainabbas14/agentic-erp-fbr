"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Alert, Card, cx, errorText } from "@/components/ui";
import { api, DashboardSummary, fmt } from "@/lib/api";
import { useAuth } from "@/lib/auth";

const rs = (v: string | number) =>
  "Rs " + Number(v).toLocaleString("en-PK", { maximumFractionDigits: 0 });

function Stat({
  label,
  value,
  note,
  href,
  tone,
}: {
  label: string;
  value: string;
  note?: React.ReactNode;
  href?: string;
  tone?: "warn";
}) {
  const body = (
    <div className="rounded-lg border border-slate-200 bg-white p-4 shadow-sm transition hover:border-slate-300">
      <p className="text-xs font-medium text-slate-500">{label}</p>
      <p className={cx("mt-1 text-2xl font-semibold tabular-nums", tone === "warn" ? "text-amber-800" : "text-slate-900")}>
        {value}
      </p>
      {note && <p className="mt-1 text-xs text-slate-500">{note}</p>}
    </div>
  );
  return href ? <Link href={href}>{body}</Link> : body;
}

/** Daily invoiced sales, last 30 days. One series, so no legend; hover shows the day. */
function SalesTrend({ points }: { points: DashboardSummary["trend"] }) {
  const [hover, setHover] = useState<number | null>(null);
  const W = 720;
  const H = 180;
  const pad = { l: 8, r: 8, t: 12, b: 22 };
  const values = points.map((p) => Number(p.sales));
  const max = Math.max(...values, 1);
  const step = (W - pad.l - pad.r) / points.length;
  const barW = Math.max(4, step - 4);
  const y = (v: number) => pad.t + (H - pad.t - pad.b) * (1 - v / max);
  const base = H - pad.b;
  const label = (d: string) => new Date(d + "T00:00:00").toLocaleDateString("en-PK", { day: "numeric", month: "short" });
  const h = hover !== null ? points[hover] : null;

  return (
    <div className="relative">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label="Daily invoiced sales, last 30 days">
        {[0.5, 1].map((f) => (
          <line key={f} x1={pad.l} x2={W - pad.r} y1={y(max * f)} y2={y(max * f)} stroke="#e2e8f0" strokeDasharray="2 4" />
        ))}
        <line x1={pad.l} x2={W - pad.r} y1={base} y2={base} stroke="#cbd5e1" />
        {points.map((p, i) => {
          const v = Number(p.sales);
          const x = pad.l + i * step + (step - barW) / 2;
          const top = y(v);
          const hgt = base - top;
          return (
            <g key={p.day} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
              {/* Hit target: the whole column, bigger than the bar. */}
              <rect x={pad.l + i * step} y={pad.t} width={step} height={base - pad.t} fill="transparent" />
              {v > 0 && (
                <path
                  d={`M${x},${base} V${top + Math.min(4, hgt)} q0,-${Math.min(4, hgt)} ${Math.min(4, barW / 2)},-${Math.min(4, hgt)} H${x + barW - Math.min(4, barW / 2)} q${Math.min(4, barW / 2)},0 ${Math.min(4, barW / 2)},${Math.min(4, hgt)} V${base} Z`}
                  fill={hover === i ? "#065f46" : "#059669"}
                />
              )}
            </g>
          );
        })}
        {[0, Math.floor(points.length / 2), points.length - 1].map((i) => (
          <text
            key={i}
            x={pad.l + i * step + step / 2}
            y={H - 6}
            textAnchor={i === 0 ? "start" : i === points.length - 1 ? "end" : "middle"}
            className="fill-slate-500 text-[11px]"
          >
            {label(points[i].day)}
          </text>
        ))}
        <text x={W - pad.r} y={y(max) - 3} textAnchor="end" className="fill-slate-400 text-[11px]">
          {rs(max)}
        </text>
      </svg>
      {h && (
        <div
          className="pointer-events-none absolute top-0 rounded-md border border-slate-200 bg-white px-2.5 py-1.5 text-xs shadow"
          style={{ left: `${Math.min(80, ((hover ?? 0) / points.length) * 100)}%` }}
        >
          <p className="font-medium text-slate-900">{label(h.day)}</p>
          <p className="text-slate-600 tabular-nums">
            {rs(h.sales)} · {h.invoices} invoice{h.invoices === 1 ? "" : "s"}
          </p>
        </div>
      )}
    </div>
  );
}

export default function Overview() {
  const { me } = useAuth();
  const [s, setS] = useState<DashboardSummary | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<DashboardSummary>("/dashboard/summary").then(setS).catch((e) => setError(errorText(e)));
  }, []);

  if (!me) return null;
  const missingTaxIds = !me.tenant.ntn || !me.tenant.strn;
  const change =
    s && Number(s.sales_last_month_to_date) > 0
      ? Math.round(((Number(s.sales_this_month) - Number(s.sales_last_month_to_date)) / Number(s.sales_last_month_to_date)) * 100)
      : null;
  const fbrProblems = s ? (s.fbr.rejected ?? 0) + (s.fbr.failed ?? 0) : 0;

  return (
    <div className="max-w-6xl space-y-6">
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
      {error && <Alert>{error}</Alert>}
      {!s && !error && <p className="text-sm text-slate-500">Loading…</p>}

      {s && (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Stat
              label="Sales this month"
              value={rs(s.sales_this_month)}
              note={
                <>
                  {s.invoices_this_month} invoice{s.invoices_this_month === 1 ? "" : "s"}
                  {change !== null && ` · ${change >= 0 ? "+" : ""}${change}% vs same days last month`}
                </>
              }
              href="/dashboard/sales"
            />
            <Stat label="Customers owe you" value={rs(s.receivables)} note={`Payables ${rs(s.payables)}`} href="/dashboard/reports" />
            <Stat
              label="Overdue"
              value={rs(s.overdue)}
              tone={s.overdue_count ? "warn" : undefined}
              note={`${s.overdue_count} invoice${s.overdue_count === 1 ? "" : "s"} past due date`}
              href="/dashboard/reports"
            />
            <Stat
              label="WhatsApp"
              value={`${s.whatsapp_open_suggestions} to review`}
              note={`${s.whatsapp_unread} unread message${s.whatsapp_unread === 1 ? "" : "s"}`}
              href="/dashboard/whatsapp"
            />
          </div>

          <Card title="Invoiced sales, last 30 days">
            <SalesTrend points={s.trend} />
          </Card>

          <div className="grid gap-4 lg:grid-cols-3">
            <Card title="FBR digital invoicing" actions={<Link className="text-xs text-emerald-800" href="/dashboard/fbr">Open</Link>}>
              <dl className="grid grid-cols-2 gap-y-2 text-sm">
                {(["accepted", "pending", "rejected", "failed"] as const).map((k) => (
                  <div key={k} className="contents">
                    <dt className="capitalize text-slate-600">{k}</dt>
                    <dd className={cx("text-right tabular-nums font-medium", (k === "rejected" || k === "failed") && s.fbr[k] ? "text-red-700" : "")}>
                      {s.fbr[k] ?? 0}
                    </dd>
                  </div>
                ))}
              </dl>
              {fbrProblems > 0 && (
                <p className="mt-3 text-xs text-red-700">⚠ {fbrProblems} invoice(s) need attention before they reach FBR.</p>
              )}
            </Card>

            <Card title="Low stock" actions={<Link className="text-xs text-emerald-800" href="/dashboard/stock">Stock</Link>}>
              {s.low_stock.length === 0 ? (
                <p className="text-sm text-slate-500">Everything is above its reorder level.</p>
              ) : (
                <ul className="space-y-2 text-sm">
                  {s.low_stock.map((r) => (
                    <li key={r.product_id} className="flex justify-between gap-2">
                      <span className="truncate">{r.name}</span>
                      <span className="shrink-0 tabular-nums text-amber-800">
                        {fmt.qty(r.on_hand)} <span className="text-slate-400">/ {fmt.qty(r.reorder_level)}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>

            <Card title="Top customers, 30 days">
              {s.top_customers.length === 0 ? (
                <p className="text-sm text-slate-500">No invoices yet.</p>
              ) : (
                <ul className="space-y-2 text-sm">
                  {s.top_customers.map((c) => (
                    <li key={c.name} className="flex justify-between gap-2">
                      <span className="truncate">{c.name}</span>
                      <span className="shrink-0 tabular-nums">{rs(c.sales)}</span>
                    </li>
                  ))}
                </ul>
              )}
              <p className="mt-3 text-xs text-slate-500">{s.open_orders} sales order(s) waiting to be invoiced.</p>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
