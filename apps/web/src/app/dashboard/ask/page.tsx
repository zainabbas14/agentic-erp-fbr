"use client";

import { useState } from "react";
import { Alert, Button, Card, errorText } from "@/components/ui";
import { post } from "@/lib/api";

interface Step {
  tool: string;
  arguments: Record<string, unknown>;
  result: unknown;
}
interface Answer {
  answer: string;
  steps: Step[];
  provider: string;
  latency_ms: number;
}

const EXAMPLES = [
  "Who owes us money more than 30 days?",
  "How much did we sell this month?",
  "Which products are low on stock?",
  "Any invoices FBR rejected?",
  "Unpaid invoices",
  "Which suppliers do we owe?",
];

export default function AskPage() {
  const [q, setQ] = useState("");
  const [history, setHistory] = useState<{ q: string; a: Answer }[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function ask(question: string) {
    if (!question.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const a = await post<Answer>("/ai/ask", { question });
      setHistory((h) => [{ q: question, a }, ...h]);
      setQ("");
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="max-w-3xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Ask your data</h1>
        <p className="text-sm text-slate-600">
          Answers come from read-only lookups on this business&apos;s data. The AI never writes database queries, and every answer shows the lookups behind it.
        </p>
      </div>
      <Card>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            ask(q);
          }}
          className="flex gap-2"
        >
          <input aria-label="Question" value={q} onChange={(e) => setQ(e.target.value)} placeholder="e.g. Who owes us money more than 30 days?" className="flex-1 rounded-md border border-slate-300 px-3 py-2 text-sm" />
          <Button type="submit" disabled={busy || !q.trim()}>
            {busy ? "Thinking…" : "Ask"}
          </Button>
        </form>
        <div className="mt-3 flex flex-wrap gap-1">
          {EXAMPLES.map((e) => (
            <button key={e} onClick={() => ask(e)} className="rounded-full border border-slate-300 px-2 py-0.5 text-xs text-slate-600 hover:bg-slate-50">
              {e}
            </button>
          ))}
        </div>
      </Card>
      {error && <Alert>{error}</Alert>}
      {history.map(({ q, a }, i) => (
        <Card key={i} title={q}>
          <p className="text-sm whitespace-pre-wrap">{a.answer}</p>
          <details className="mt-3 text-xs text-slate-600">
            <summary className="cursor-pointer">
              How I got this · {a.steps.length} lookup{a.steps.length === 1 ? "" : "s"} · {a.provider === "heuristic" ? "rule-based" : a.provider} · {a.latency_ms} ms
            </summary>
            {a.steps.map((s, j) => (
              <div key={j} className="mt-2">
                <p>
                  <span className="font-mono font-medium">{s.tool}</span>({JSON.stringify(s.arguments)})
                </p>
                <pre className="mt-1 max-h-60 overflow-auto rounded bg-slate-50 p-2">{JSON.stringify(s.result, null, 2)}</pre>
              </div>
            ))}
          </details>
        </Card>
      ))}
    </div>
  );
}
