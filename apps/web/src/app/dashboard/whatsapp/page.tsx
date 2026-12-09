"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Button, Card, cx, errorText } from "@/components/ui";
import { api, fmt, post } from "@/lib/api";
import { can, useAuth } from "@/lib/auth";

interface Conversation {
  id: string;
  wa_id: string;
  profile_name: string | null;
  party_id: string | null;
  party_name: string | null;
  unread: number;
  last_message_at: string | null;
  last_preview: string | null;
  open_suggestions: number;
}
interface Message {
  id: string;
  direction: "in" | "out";
  body: string;
  delivery: string | null;
  agent_status: string | null;
  created_at: string;
}
interface Suggestion {
  id: string;
  message_id: string;
  status: "open" | "approved" | "dismissed";
  intent: string;
  language: string;
  summary: string | null;
  items: { query: string; qty: number; sku: string | null; name: string | null; uom: string | null }[];
  unmatched: string[];
  notes: string[];
  document_id: string | null;
  document_number: string | null;
  document_status: string | null;
  quote_total: string | null;
  reply_draft: string;
  grounded: boolean;
  provider: string;
  created_at: string;
}
interface Thread {
  conversation: Conversation;
  messages: Message[];
  suggestions: Suggestion[];
}

const INTENT: Record<string, string> = {
  order: "Order",
  price_inquiry: "Price question",
  stock_inquiry: "Stock question",
  payment: "Payment",
  complaint: "Complaint",
  other: "Other",
};
const LANG: Record<string, string> = { en: "English", ur: "Urdu", roman_ur: "Roman Urdu" };

const SAMPLES = [
  { label: "Roman Urdu order", wa: "923001234567", name: "Ali Traders", text: "Bhai 10 bori chawal aur 5 tel bhej do kal tak" },
  { label: "Urdu price question", wa: "923211112233", name: "Kareem Store", text: "چاول کی قیمت کیا ہے؟" },
  { label: "English order, unknown number", wa: "923335556677", name: "Bilal Kiryana", text: "Please send 12 mango juice and 2 dozen cooking oil" },
  { label: "Complaint", wa: "923001234567", name: "Ali Traders", text: "pichli delivery mein 3 tel ke dabbay kharab thay" },
];

function Simulator({ onSent }: { onSent: (convId: string) => void }) {
  const [wa, setWa] = useState(SAMPLES[0].wa);
  const [name, setName] = useState(SAMPLES[0].name);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function send(e?: React.FormEvent) {
    e?.preventDefault();
    if (!text.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const t = await post<Thread>("/whatsapp/simulate", { wa_id: wa, name, text });
      setText("");
      onSent(t.conversation.id);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card title="Customer simulator">
      <form onSubmit={send} className="space-y-2 text-sm">
        <p className="text-xs text-slate-500">Sends a message as a customer, through the same signed webhook Meta would call.</p>
        {error && <Alert>{error}</Alert>}
        <div className="grid grid-cols-2 gap-2">
          <input aria-label="Customer WhatsApp number" value={wa} onChange={(e) => setWa(e.target.value)} className="rounded border border-slate-300 px-2 py-1 font-mono text-xs" />
          <input aria-label="Customer name" value={name} onChange={(e) => setName(e.target.value)} className="rounded border border-slate-300 px-2 py-1 text-xs" />
        </div>
        <textarea
          aria-label="Customer message"
          rows={2}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Type as the customer…"
          className="w-full rounded border border-slate-300 px-2 py-1"
        />
        <div className="flex flex-wrap gap-1">
          {SAMPLES.map((s) => (
            <button
              key={s.label}
              type="button"
              onClick={() => (setWa(s.wa), setName(s.name), setText(s.text))}
              className="rounded-full border border-slate-300 px-2 py-0.5 text-xs text-slate-600 hover:bg-slate-50"
            >
              {s.label}
            </button>
          ))}
        </div>
        <Button type="submit" disabled={busy || !text.trim()} className="w-full">
          {busy ? "Agent is reading…" : "Send as customer"}
        </Button>
      </form>
    </Card>
  );
}

function SuggestionCard({ s, thread, onChange, editable }: { s: Suggestion; thread: Thread; onChange: (t: Thread) => void; editable: boolean }) {
  const [reply, setReply] = useState(s.reply_draft);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const open = s.status === "open";

  async function run(fn: () => Promise<Thread>) {
    setBusy(true);
    setError(null);
    try {
      onChange(await fn());
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  const unknownCustomer = !thread.conversation.party_id && s.intent === "order";
  return (
    <div className={cx("space-y-3 rounded-lg border p-4 text-sm", open ? "border-emerald-300 bg-emerald-50/40" : "border-slate-200 opacity-70")}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded bg-slate-900 px-1.5 py-0.5 text-xs font-medium text-white">{INTENT[s.intent] ?? s.intent}</span>
        <span className="text-xs text-slate-600">{LANG[s.language] ?? s.language}</span>
        <span className="ml-auto text-xs text-slate-500">
          {s.provider === "heuristic" ? "rule-based reader" : s.provider} · {s.status}
        </span>
      </div>
      {error && <Alert>{error}</Alert>}
      {s.items.length > 0 && (
        <ul className="space-y-0.5">
          {s.items.map((i, n) => (
            <li key={n}>
              <span className="font-mono text-xs">{i.sku}</span> {i.name} × {i.qty} {i.uom}
              <span className="text-xs text-slate-500"> (“{i.query}”)</span>
            </li>
          ))}
        </ul>
      )}
      {s.unmatched.length > 0 && <p className="text-xs text-amber-800">Not in catalogue: {s.unmatched.join(", ")}</p>}
      {s.notes.map((n, i) => (
        <p key={i} className="text-xs text-amber-800">
          ⚠ {n}
        </p>
      ))}
      {s.document_id && (
        <p>
          {s.document_status === "draft" ? "Draft order" : "Order"}{" "}
          <Link className="font-mono text-emerald-800 hover:underline" href={`/dashboard/documents/${s.document_id}`}>
            {s.document_number ?? "(draft)"}
          </Link>
          {s.quote_total && <span> · total Rs {fmt.money(s.quote_total)} incl. tax</span>}
        </p>
      )}
      {unknownCustomer && open && editable && (
        <Button variant="ghost" className="text-xs" disabled={busy} onClick={() => run(() => post<Thread>(`/whatsapp/conversations/${thread.conversation.id}/link`, {}))}>
          Add {thread.conversation.profile_name ?? "this number"} as a customer and draft the order
        </Button>
      )}
      <div>
        <p className="mb-1 flex items-center gap-2 text-xs font-medium text-slate-600">
          Reply draft
          {!s.grounded && <span className="rounded bg-amber-100 px-1 text-amber-900">model reply failed the number check, template used</span>}
        </p>
        <textarea
          aria-label="Reply draft"
          rows={Math.min(8, reply.split("\n").length + 1)}
          value={reply}
          onChange={(e) => setReply(e.target.value)}
          disabled={!open || !editable}
          dir="auto"
          className="w-full rounded border border-slate-300 bg-white px-2 py-1"
        />
      </div>
      {open && editable && (
        <div className="flex flex-wrap gap-2">
          <Button disabled={busy} onClick={() => run(() => post<Thread>(`/whatsapp/suggestions/${s.id}/approve`, { reply_text: reply, issue_order: true }))}>
            {s.document_id ? "Confirm order & send reply" : "Send reply"}
          </Button>
          {s.document_id && (
            <Button variant="ghost" disabled={busy} onClick={() => run(() => post<Thread>(`/whatsapp/suggestions/${s.id}/approve`, { reply_text: reply, issue_order: false }))}>
              Send reply only
            </Button>
          )}
          <Button variant="danger" disabled={busy} onClick={() => run(() => post<Thread>(`/whatsapp/suggestions/${s.id}/dismiss`))}>
            Dismiss
          </Button>
        </div>
      )}
    </div>
  );
}

export default function WhatsAppPage() {
  const { me } = useAuth();
  const editable = can.writeSales(me);
  const [convs, setConvs] = useState<Conversation[]>([]);
  const [active, setActive] = useState<string | null>(null);
  const [thread, setThread] = useState<Thread | null>(null);
  const [manual, setManual] = useState("");
  const [error, setError] = useState<string | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  const loadConvs = useCallback(async () => {
    try {
      const list = await api<Conversation[]>("/whatsapp/conversations");
      setConvs(list);
      setActive((a) => a ?? list[0]?.id ?? null);
    } catch (e) {
      setError(errorText(e));
    }
  }, []);

  const loadThread = useCallback(async (id: string) => {
    try {
      setThread(await api<Thread>(`/whatsapp/conversations/${id}`));
    } catch (e) {
      setError(errorText(e));
    }
  }, []);

  useEffect(() => {
    loadConvs();
    const t = setInterval(loadConvs, 4000);
    return () => clearInterval(t);
  }, [loadConvs]);

  useEffect(() => {
    if (!active) return;
    loadThread(active);
    const t = setInterval(() => loadThread(active), 4000);
    return () => clearInterval(t);
  }, [active, loadThread]);

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [thread?.messages.length]);

  async function sendManual(e: React.FormEvent) {
    e.preventDefault();
    if (!thread || !manual.trim()) return;
    try {
      setThread(await post<Thread>(`/whatsapp/conversations/${thread.conversation.id}/reply`, { text: manual }));
      setManual("");
    } catch (err) {
      setError(errorText(err));
    }
  }

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-semibold">WhatsApp inbox</h1>
        <p className="text-sm text-slate-600">The agent reads each message, drafts the order and the reply. Nothing is sent or confirmed until you approve it.</p>
      </div>
      {error && <Alert>{error}</Alert>}
      <div className="grid grid-cols-[18rem_1fr_24rem] gap-4">
        <div className="space-y-4">
          {editable && (
            <Simulator
              onSent={(id) => {
                setActive(id);
                loadConvs();
                loadThread(id);
              }}
            />
          )}
          <Card title="Chats">
            <ul className="-m-5 divide-y divide-slate-100">
              {convs.map((c) => (
                <li key={c.id}>
                  <button onClick={() => setActive(c.id)} className={cx("w-full px-4 py-3 text-left text-sm hover:bg-slate-50", active === c.id && "bg-emerald-50")}>
                    <div className="flex items-center gap-2">
                      <span className="truncate font-medium">{c.party_name ?? c.profile_name ?? `+${c.wa_id}`}</span>
                      {c.open_suggestions > 0 && <span className="ml-auto rounded-full bg-emerald-700 px-1.5 text-xs text-white">{c.open_suggestions}</span>}
                    </div>
                    <p className="truncate text-xs text-slate-500" dir="auto">
                      {c.last_preview}
                    </p>
                  </button>
                </li>
              ))}
              {convs.length === 0 && <li className="px-4 py-6 text-center text-sm text-slate-500">No chats yet. Use the simulator.</li>}
            </ul>
          </Card>
        </div>

        <Card title={thread ? `${thread.conversation.party_name ?? thread.conversation.profile_name ?? ""} · +${thread.conversation.wa_id}` : "Conversation"}>
          {thread ? (
            <div className="flex h-[32rem] flex-col">
              <div className="flex-1 space-y-2 overflow-y-auto pr-1">
                {thread.messages.map((m) => (
                  <div key={m.id} className={cx("flex", m.direction === "out" ? "justify-end" : "justify-start")}>
                    <div className={cx("max-w-[75%] rounded-lg px-3 py-2 text-sm whitespace-pre-wrap shadow-sm", m.direction === "out" ? "bg-emerald-100" : "bg-white ring-1 ring-slate-200")} dir="auto">
                      {m.body}
                      <p className="mt-1 text-right text-[10px] text-slate-500">
                        {new Date(m.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
                        {m.direction === "out" && m.delivery && ` · ${m.delivery}`}
                        {m.direction === "in" && m.agent_status === "pending" && " · agent reading…"}
                      </p>
                    </div>
                  </div>
                ))}
                <div ref={bottom} />
              </div>
              {editable && (
                <form onSubmit={sendManual} className="mt-3 flex gap-2">
                  <input aria-label="Type a reply" value={manual} onChange={(e) => setManual(e.target.value)} placeholder="Write your own reply…" dir="auto" className="flex-1 rounded-md border border-slate-300 px-3 py-2 text-sm" />
                  <Button type="submit" variant="ghost" disabled={!manual.trim()}>
                    Send
                  </Button>
                </form>
              )}
            </div>
          ) : (
            <p className="text-sm text-slate-500">Pick a chat.</p>
          )}
        </Card>

        <div className="space-y-3">
          <h2 className="text-sm font-semibold">Agent suggestions</h2>
          {thread?.suggestions.length ? (
            thread.suggestions.map((s) => <SuggestionCard key={s.id} s={s} thread={thread} onChange={setThread} editable={editable} />)
          ) : (
            <p className="text-sm text-slate-500">None for this chat.</p>
          )}
        </div>
      </div>
    </div>
  );
}
