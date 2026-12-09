"""Evaluate the order reader on a labelled set of WhatsApp messages.

    python -m app.ai.eval                       # current LLM_PROVIDER (default: heuristic)
    LLM_PROVIDER=anthropic LLM_API_KEY=... python -m app.ai.eval --out evals/results-anthropic.json

Scores:
  intent accuracy        intent label matches
  language accuracy      en / ur / roman_ur matches
  item F1                for orders: (SKU, qty) pairs must match exactly;
                         for other intents: SKUs only (quantities are incidental)
  exact match            intent and every item right
Results are broken down by language, since Urdu script and Roman Urdu are the hard cases.

Two sets: `dev` was written first and used while building the rule-based reader, so its
score is optimistic by construction; `holdout` was written afterwards and not tuned on.
"""

import argparse
import json
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.ai import llm as llm_mod
from app.ai import nlp, orders

ROOT = Path(__file__).resolve().parents[2] / "evals"


@dataclass
class Score:
    n: int = 0
    intent_ok: int = 0
    lang_ok: int = 0
    exact: int = 0
    tp: int = 0
    fp: int = 0
    fn: int = 0

    def add(self, other: "Score") -> None:
        for f in ("n", "intent_ok", "lang_ok", "exact", "tp", "fp", "fn"):
            setattr(self, f, getattr(self, f) + getattr(other, f))

    def report(self) -> dict[str, float]:
        p = self.tp / (self.tp + self.fp) if self.tp + self.fp else 1.0
        r = self.tp / (self.tp + self.fn) if self.tp + self.fn else 1.0
        return {
            "n": self.n,
            "intent_accuracy": round(self.intent_ok / self.n, 3) if self.n else 0,
            "language_accuracy": round(self.lang_ok / self.n, 3) if self.n else 0,
            "item_precision": round(p, 3),
            "item_recall": round(r, 3),
            "item_f1": round(2 * p * r / (p + r), 3) if p + r else 0,
            "exact_match": round(self.exact / self.n, 3) if self.n else 0,
        }


SETS = {
    # Written first and used while building the rules: a regression check, not a fair score.
    "dev": "orders.jsonl",
    # Written afterwards and never tuned against: the honest number.
    "holdout": "holdout.jsonl",
}


def load(which: str = "holdout") -> tuple[list[nlp.CatalogItem], list[dict[str, Any]]]:
    cat = [
        nlp.CatalogItem(str(i), c["sku"], c["name"], c["uom"])
        for i, c in enumerate(json.loads((ROOT / "catalog.json").read_text()))
    ]
    files = list(SETS.values()) if which == "all" else [SETS[which]]
    rows = [
        json.loads(line)
        for f in files
        for line in (ROOT / f).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return cat, rows


def score_one(ex: dict[str, Any], got: orders.Extraction) -> tuple[Score, list[str]]:
    s = Score(n=1)
    problems: list[str] = []
    s.intent_ok = int(got.intent == ex["intent"])
    s.lang_ok = int(got.language == ex["language"])
    if not s.intent_ok:
        problems.append(f"intent {got.intent} != {ex['intent']}")
    # Orders must get quantities right; for other intents only the products count.
    order = ex["intent"] == "order"
    want: set[tuple[str | None, float]] = {
        (sku, float(q) if order else 0.0) for sku, q in ex["items"]
    }
    have: set[tuple[str | None, float]] = {
        (i.sku, float(i.qty) if order else 0.0) for i in got.items
    }
    s.tp, s.fp, s.fn = len(want & have), len(have - want), len(want - have)
    if want != have:
        problems.append(f"items {sorted(map(str, have))} != {sorted(map(str, want))}")
    s.exact = int(s.intent_ok and want == have)
    return s, problems


def run(
    model: llm_mod.LLM | None = None, *, which: str = "holdout", verbose: bool = False
) -> dict[str, Any]:
    cat, rows = load(which)
    total, by_lang = Score(), {"en": Score(), "roman_ur": Score(), "ur": Score()}
    latencies: list[float] = []
    failures: list[dict[str, Any]] = []
    for ex in rows:
        started = time.monotonic()
        got = orders.extract(model, ex["text"], cat)
        latencies.append((time.monotonic() - started) * 1000)
        s, problems = score_one(ex, got)
        total.add(s)
        by_lang[ex["language"]].add(s)
        if problems:
            failures.append({"id": ex["id"], "text": ex["text"], "problems": problems})
            if verbose:
                print(f"  ✗ {ex['id']}: {'; '.join(problems)}")
    provider, model_name = llm_mod.describe() if model else ("heuristic", "rules-v1")
    return {
        "set": which,
        "provider": provider,
        "model": model_name,
        "overall": total.report(),
        "by_language": {k: v.report() for k, v in by_lang.items()},
        "latency_ms": {
            "mean": round(statistics.mean(latencies), 1),
            "p95": round(sorted(latencies)[int(0.95 * (len(latencies) - 1))], 1),
        },
        "failures": failures,
    }


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--out", help="write results JSON here")
    ap.add_argument("-v", "--verbose", action="store_true", help="list every miss")
    ap.add_argument("--set", choices=["dev", "holdout", "all"], default="holdout")
    args = ap.parse_args()
    res = run(llm_mod.get_llm(), which=args.set, verbose=args.verbose)
    o = res["overall"]
    print(f"\nSet: {res['set']} · provider: {res['provider']} ({res['model']}) · {o['n']} messages")
    print(f"{'':12}{'intent':>8}{'lang':>8}{'item F1':>9}{'exact':>8}")
    for name, r in [("overall", o), *res["by_language"].items()]:
        print(
            f"{name:12}{r['intent_accuracy']:>8.0%}{r['language_accuracy']:>8.0%}{r['item_f1']:>9.0%}{r['exact_match']:>8.0%}"
        )
    print(f"latency: mean {res['latency_ms']['mean']} ms, p95 {res['latency_ms']['p95']} ms")
    if args.out:
        Path(args.out).write_text(json.dumps(res, indent=2, ensure_ascii=False))
        print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
