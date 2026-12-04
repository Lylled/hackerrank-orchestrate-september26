"""Build evaluation/usage_report.md from the LLM call log of one run.

Usage: python code/evaluation/usage_report.py runs/<timestamp>-run [--output-run runs/<timestamp>-run]
Tokens are summed from the API usage fields recorded per call; cache hits made no API call and count 0.
--output-run names a later run that wrote output.csv from the first run's cached responses; the report
checks that it made no API call and used exactly the first run's responses, and says so."""
import argparse
import csv
import json
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parent.parent
REPORT = CODE_DIR / "evaluation" / "usage_report.md"
# USD per million tokens (input, output), Anthropic list prices for the model used.
PRICES = {"claude-opus-5-5": (Decimal("4"), Decimal("20"))}
PROVIDER = "Anthropic (Claude API)"


def _usd(value: Decimal | None, unpriced: list[str]) -> str:
    if value is None:
        return "unknown (no price for " + ", ".join(f"`{m}`" for m in unpriced) + ")"
    return f"${value.quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP)}"


def summarize(calls: list[dict], requests: int) -> dict:
    per_model: dict[str, dict] = defaultdict(lambda: {"calls": 0, "cache_hits": 0, "errors": 0, "invalid": 0,
                                                      "input": 0, "output": 0})
    for call in calls:
        stats = per_model[call["model"]]
        if call.get("cached"):
            stats["cache_hits"] += 1
            continue
        stats["calls"] += 1
        stats["errors"] += "error" in call
        stats["invalid"] += call.get("valid") is False
        stats["input"] += call.get("input_tokens", 0)
        stats["output"] += call.get("output_tokens", 0)
    for model, stats in per_model.items():
        if model not in PRICES:  # e.g. a refusal-fallback model; its tokens are still reported
            stats["cost"] = None
            continue
        price_in, price_out = PRICES[model]
        stats["cost"] = (Decimal(stats["input"]) * price_in + Decimal(stats["output"]) * price_out) / Decimal(1_000_000)
    total = {key: sum(s[key] for s in per_model.values()) for key in ("calls", "cache_hits", "errors", "invalid",
                                                                       "input", "output")}
    costs = [s["cost"] for s in per_model.values()]
    total["cost"] = None if None in costs else sum(costs, Decimal(0))
    return {"per_model": dict(per_model), "total": total, "requests": requests}


def _load(run_dir: Path) -> list[dict]:
    return [json.loads(line) for line in (run_dir / "llm_calls.jsonl").read_text(encoding="utf-8").splitlines()]


def replay_note(calls: list[dict], replay: list[dict], replay_dir: Path) -> str:
    api_calls = sum(not c.get("cached") for c in replay)
    same = {c["cache_key"] for c in replay} == {c["cache_key"] for c in calls}
    if api_calls or not same:
        raise SystemExit(f"{replay_dir.name} is not a pure replay of the recorded run "
                         f"({api_calls} API calls, same responses: {same})")
    return (f"- `output.csv` was written by run `{replay_dir.name}` with the final code from this run's cached "
            f"model responses: {len(replay)} cache hits, 0 API calls, the same responses.")


def render(summary: dict, run_dir: Path, note: str | None = None) -> str:
    total, n = summary["total"], summary["requests"]
    unpriced = sorted(m for m, s in summary["per_model"].items() if s["cost"] is None)
    tokens = total["input"] + total["output"]
    lines = [
        "# Usage report — final full-dataset run",
        "",
        f"- Run: `{run_dir.name}` (call log `llm_calls.jsonl` in that run folder; not part of the submission)",
        f"- Requests in `dataset/requests.csv`: {n}",
        "- The model only extracts facts from messages and images; every decision is computed in code.",
        "  Requests without messages or images need no model call.",
        "- Output tokens include the model's thinking tokens (billed as output).",
        *([note] if note else []),
        "",
        "## Per model",
        "",
        "| Provider | Model | API calls | Cache hits | Errors | Invalid responses | Input tokens | Output tokens | Estimated cost (USD) |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for model, s in sorted(summary["per_model"].items()):
        lines.append(f"| {PROVIDER} | `{model}` | {s['calls']} | {s['cache_hits']} | {s['errors']} | {s['invalid']} | "
                     f"{s['input']:,} | {s['output']:,} | {_usd(s['cost'], [model])} |")
    lines += [
        "",
        "## Overall",
        "",
        "| Metric | Value |",
        "|---|---:|",
        f"| Model API calls | {total['calls']} |",
        f"| Input tokens | {total['input']:,} |",
        f"| Output tokens | {total['output']:,} |",
        f"| Total tokens | {tokens:,} |",
        f"| Average tokens per request | {Decimal(tokens) / n:,.1f} |",
        f"| Average model calls per request | {Decimal(total['calls']) / n:.2f} |",
        f"| Estimated total cost | {_usd(total['cost'], unpriced)} |",
        f"| Estimated cost per request | {_usd(None if total['cost'] is None else total['cost'] / n, unpriced)} |",
        "",
        "Pricing used: " + "; ".join(f"`{m}` ${p[0]} per million input tokens, ${p[1]} per million output tokens"
                                     for m, p in PRICES.items()) + ".",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--output-run", type=Path)
    parser.add_argument("--requests-csv", type=Path, default=CODE_DIR.parent / "dataset" / "requests.csv")
    args = parser.parse_args()
    calls = _load(args.run_dir)
    note = replay_note(calls, _load(args.output_run), args.output_run) if args.output_run else None
    with args.requests_csv.open(encoding="utf-8", newline="") as handle:
        requests = sum(1 for _ in csv.DictReader(handle))
    REPORT.write_text(render(summarize(calls, requests), args.run_dir, note), encoding="utf-8")
    print(f"wrote {REPORT}")


if __name__ == "__main__":
    main()
