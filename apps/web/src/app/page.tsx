"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { DemoButton } from "@/components/DemoButton";
import { useAuth } from "@/lib/auth";

const REPO = "https://github.com/zainabbas14/agentic-erp-fbr";

const FEATURES = [
  {
    title: "FBR digital invoicing",
    body: "Posted invoices are queued to PRAL with retries and backoff, checked against FBR's rules before posting, and printed with the FBR QR code.",
  },
  {
    title: "WhatsApp order agent",
    body: "Reads orders in English, Urdu and Roman Urdu, prices them from the ERP, drafts the sales order and a reply. A person approves before anything is sent.",
  },
  {
    title: "Ask your data",
    body: "Questions like “who owes us the most?” are answered from read-only tools over the ledger, not from a model's memory.",
  },
  {
    title: "Real accounting core",
    body: "Quotation → order → invoice → credit note, purchase chain, stock at weighted average cost, customer ledgers, Pakistani sales tax and further tax.",
  },
  {
    title: "Multi-tenant by the database",
    body: "Postgres row-level security isolates every business, roles limit what each person can do, and an append-only audit log records every change.",
  },
  {
    title: "Production setup",
    body: "Docker images built by CI for x86 and ARM, HTTPS through Caddy, rate limits, request ids, nightly backups. Runs on a free Oracle Cloud VM.",
  },
];

export default function Home() {
  const { me, loading } = useAuth();
  const router = useRouter();
  useEffect(() => {
    if (!loading && me) router.replace("/dashboard");
  }, [me, loading, router]);
  if (loading || me) return null;

  return (
    <main className="mx-auto max-w-5xl px-6 py-12">
      <header className="flex items-center justify-between">
        <span className="font-mono text-sm font-semibold text-emerald-800">agentic-erp-fbr</span>
        <nav className="flex gap-4 text-sm">
          <a href={REPO} className="text-slate-600 hover:text-slate-900">
            GitHub
          </a>
          <Link href="/login" className="text-slate-600 hover:text-slate-900">
            Log in
          </Link>
        </nav>
      </header>

      <section className="mt-16 max-w-2xl">
        <h1 className="text-4xl font-semibold tracking-tight text-slate-900">
          An ERP for Pakistani businesses, with FBR e-invoicing and a WhatsApp agent built in.
        </h1>
        <p className="mt-4 text-lg text-slate-600">
          Inventory, sales and purchases, payments and ledgers for small distributors and traders. Invoices go to FBR
          automatically, and customer orders sent on WhatsApp become draft sales orders.
        </p>
        <div className="mt-8 flex max-w-md flex-col gap-3 sm:flex-row">
          <div className="flex-1">
            <DemoButton />
          </div>
          <Link
            href="/signup"
            className="flex-1 rounded-md border border-slate-300 px-3.5 py-2 text-center text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Create an account
          </Link>
        </div>
        <p className="mt-3 text-sm text-slate-500">
          The demo opens your own private business with six weeks of sample data. No sign-up; it&apos;s deleted after
          24 hours.
        </p>
      </section>

      <section className="mt-16 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {FEATURES.map((f) => (
          <div key={f.title} className="rounded-lg border border-slate-200 bg-white p-5 shadow-sm">
            <h2 className="font-semibold text-slate-900">{f.title}</h2>
            <p className="mt-2 text-sm text-slate-600">{f.body}</p>
          </div>
        ))}
      </section>

      <footer className="mt-16 border-t border-slate-200 pt-6 text-sm text-slate-500">
        Built with FastAPI, Postgres, Next.js and Docker. FBR calls in the demo go to a mock of PRAL&apos;s API.{" "}
        <a href={REPO} className="underline">
          Source on GitHub
        </a>
        .
      </footer>
    </main>
  );
}
