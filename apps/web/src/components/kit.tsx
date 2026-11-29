"use client";

import { useEffect, useRef, useState } from "react";
import { Alert, Button, errorText } from "@/components/ui";
import { api, ImportResult, Meta, upload } from "@/lib/api";

export function Modal({
  title,
  open,
  onClose,
  children,
  wide,
}: {
  title: string;
  open: boolean;
  onClose: () => void;
  children: React.ReactNode;
  wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog
      ref={ref}
      onClose={onClose}
      className={`m-auto w-full rounded-lg p-0 shadow-xl backdrop:bg-slate-900/40 ${wide ? "max-w-4xl" : "max-w-2xl"}`}
    >
      <header className="flex items-center justify-between border-b border-slate-200 px-5 py-3">
        <h2 className="font-semibold">{title}</h2>
        <button aria-label="Close" onClick={onClose} className="text-xl leading-none text-slate-500 hover:text-slate-900">
          ×
        </button>
      </header>
      <div className="max-h-[75vh] overflow-y-auto p-5">{open && children}</div>
    </dialog>
  );
}

export function Check({
  label,
  ...props
}: React.InputHTMLAttributes<HTMLInputElement> & { label: string }) {
  return (
    <label className="flex items-center gap-2 text-sm text-slate-700">
      <input type="checkbox" className="h-4 w-4 rounded border-slate-300 accent-emerald-700" {...props} />
      {label}
    </label>
  );
}

export function TextArea({ label, ...props }: React.TextareaHTMLAttributes<HTMLTextAreaElement> & { label: string }) {
  return (
    <label className="block space-y-1">
      <span className="text-sm font-medium text-slate-700">{label}</span>
      <textarea
        rows={2}
        className="block w-full rounded-md border border-slate-300 px-3 py-2 text-sm shadow-sm focus:border-emerald-600 focus:outline-none"
        {...props}
      />
    </label>
  );
}

export function SearchBox({ value, onChange, placeholder }: { value: string; onChange: (v: string) => void; placeholder: string }) {
  return (
    <input
      type="search"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      placeholder={placeholder}
      className="w-72 rounded-md border border-slate-300 px-3 py-2 text-sm shadow-sm focus:border-emerald-600 focus:outline-none"
    />
  );
}

let metaCache: Promise<Meta> | null = null;
export function useMeta(): Meta | null {
  const [meta, setMeta] = useState<Meta | null>(null);
  useEffect(() => {
    metaCache ??= api<Meta>("/meta");
    metaCache.then(setMeta).catch(() => (metaCache = null));
  }, []);
  return meta;
}

export function useDebounced<T>(value: T, ms = 250): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

function downloadCsv(name: string, header: string[], example: string[]) {
  const quote = (s: string) => (/[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s);
  const csv = [header, example].map((r) => r.map(quote).join(",")).join("\n") + "\n";
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}

/** Two-step import: validate (dry run) and show row errors, then commit. */
export function ImportDialog({
  open,
  onClose,
  onDone,
  endpoint,
  noun,
  template,
}: {
  open: boolean;
  onClose: () => void;
  onDone: () => void;
  endpoint: string;
  noun: string;
  template: { file: string; header: string[]; example: string[] };
}) {
  const [file, setFile] = useState<File | null>(null);
  const [check, setCheck] = useState<ImportResult | null>(null);
  const [done, setDone] = useState<ImportResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function reset() {
    setFile(null);
    setCheck(null);
    setDone(null);
    setError(null);
  }

  async function run(dry: boolean) {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const r = await upload<ImportResult>(`${endpoint}?dry_run=${dry}`, file);
      if (dry || r.errors.length) setCheck(r);
      else {
        setDone(r);
        onDone();
      }
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      title={`Import ${noun} from CSV`}
      open={open}
      onClose={() => {
        reset();
        onClose();
      }}
    >
      <div className="space-y-4 text-sm">
        <p className="text-slate-600">
          Rows are matched on <code className="font-mono">{template.header[0]}</code>: existing ones are updated, new ones created. If any row has an
          error, nothing is saved.{" "}
          <button className="font-medium text-emerald-800 underline" onClick={() => downloadCsv(template.file, template.header, template.example)}>
            Download a template
          </button>
        </p>
        {error && <Alert>{error}</Alert>}
        {done ? (
          <Alert tone="ok">
            Imported: {done.created} created, {done.updated} updated.
          </Alert>
        ) : (
          <>
            <input
              type="file"
              accept=".csv,text/csv"
              onChange={(e) => {
                setFile(e.target.files?.[0] ?? null);
                setCheck(null);
              }}
              className="block text-sm"
            />
            {check && check.errors.length === 0 && (
              <Alert tone="ok">
                Looks good: {check.created} new, {check.updated} to update.
              </Alert>
            )}
            {check && check.errors.length > 0 && (
              <div className="space-y-2">
                <Alert>{check.errors.length} row(s) need fixing. Nothing has been saved.</Alert>
                <ul className="max-h-60 space-y-1 overflow-y-auto rounded border border-red-200 p-2 font-mono text-xs">
                  {check.errors.map((e) => (
                    <li key={e.row}>
                      <strong>Row {e.row}</strong>
                      {e.key ? ` (${e.key})` : ""}: {e.errors.join("; ")}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <div className="flex gap-2">
              <Button variant="ghost" disabled={!file || busy} onClick={() => run(true)}>
                Check file
              </Button>
              <Button disabled={!file || busy || !check || check.errors.length > 0} onClick={() => run(false)}>
                {busy ? "Working…" : "Import"}
              </Button>
            </div>
          </>
        )}
      </div>
    </Modal>
  );
}
