"""Eval runner: python code/evaluation/main.py --split dev|heldout|edge [--no-model].

Scores every expected field per row (labels and actions exact, amounts within 0.01, payment
plan entry by entry, dates exact, explanation consistent with the row), writes
runs/<ts>-eval-<split>/report.json and prints the diff against the previous report."""
import argparse
import csv
import json
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from buyorwait import config  # noqa: E402
from buyorwait.data_loading import load_dataset  # noqa: E402
from buyorwait.forecast import build_forecast  # noqa: E402
from buyorwait.explanations import explanation_matches_fields  # noqa: E402
from buyorwait.pipeline import new_run_dir, run  # noqa: E402
from buyorwait.schemas import OutputRow  # noqa: E402

HELDOUT_FILE = config.REPO_ROOT / "evaluation" / "heldout_samples.txt"
FIXTURES_DIR = CODE_DIR / "tests" / "fixtures"
FIELDS = ["amount_safe_to_pay", "affordability_status", "recommended_payment_method", "payment_plan",
          "earliest_date_for_full_payment", "spending_changes_needed", "explanation_consistent"]
TOLERANCE = Decimal("0.01")


def heldout_ids() -> set[str]:
    lines = HELDOUT_FILE.read_text(encoding="utf-8").splitlines()
    return {line.strip() for line in lines if line.strip() and not line.startswith("#")}


def _read_csv(path: Path) -> dict[str, dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return {row["request_id"]: row for row in csv.DictReader(handle)}


def _amount_equal(a: str, b: str) -> bool:
    if not a or not b:
        return a == b
    return abs(Decimal(a) - Decimal(b)) <= TOLERANCE


def _plan_equal(a: str, b: str) -> bool:
    if a == "none" or b == "none":
        return a == b
    pa, pb = a.split("|"), b.split("|")
    return len(pa) == len(pb) and all(
        x.split(":")[0] == y.split(":")[0] and _amount_equal(x.split(":")[1], y.split(":")[1]) for x, y in zip(pa, pb))


def score_row(got: dict, expected: dict, context: dict) -> dict:
    row = OutputRow(**{k: got[k] for k in OutputRow.model_fields})
    mismatches = explanation_matches_fields(got["decision_explanation"], row, context)
    return {
        "amount_safe_to_pay": _amount_equal(got["amount_safe_to_pay"], expected["amount_safe_to_pay"]),
        "affordability_status": got["affordability_status"] == expected["affordability_status"],
        "recommended_payment_method": got["recommended_payment_method"] == expected["recommended_payment_method"],
        "payment_plan": _plan_equal(got["payment_plan"], expected["payment_plan"]),
        "earliest_date_for_full_payment": got["earliest_date_for_full_payment"] == expected["earliest_date_for_full_payment"],
        "spending_changes_needed": got["spending_changes_needed"] == expected["spending_changes_needed"],
        "explanation_consistent": not mismatches,
        "explanation_problems": mismatches,
    }


def _unknown_amount_dates(ds, request, profile) -> set[date]:
    """Dates the "could not be confirmed" fallback may cite, from a forecast built without evidence
    and with the pipeline's date rule. A consistency check only: it cannot catch a wrong projection.
    A request whose forecast cannot be built adds no dates (the eval never stops on one row)."""
    if profile is None:
        return set()
    try:
        _, _, unknowns, _ = build_forecast(profile, request, ds.events_by_user.get(request.user_id, []), ds.rates)
    except Exception:
        return set()
    return {u.on if u.projected else u.conversion_date for u in unknowns}


def _context(data_dir: Path, requests_file: str) -> dict[str, dict]:
    """Facts an explanation may cite besides the output columns: minimum, requested amount, deadline."""
    ds = load_dataset(data_dir, requests_file)
    out = {}
    for r in ds.requests:
        profile = ds.profiles.get(r.user_id)
        amounts = {r.requested_amount} | ({profile.minimum_balance_to_keep} if profile else set())
        dates: set[date] = {r.desired_completion_date}
        for e in ds.events_by_user.get(r.user_id, []):
            if e.amount is None:
                dates.add(e.cash_date)  # due date of an unconfirmed bill
        dates |= _unknown_amount_dates(ds, r, profile)
        out[r.request_id] = {"amounts": amounts, "dates": dates}
    return out


def _evaluate(data_dir: Path, requests_file: str, expected_path: Path, ids: set[str] | None,
              use_model: bool, run_dir: Path, label: str) -> list[dict]:
    case_dir = run_dir / label  # own review file and call log per case
    case_dir.mkdir(parents=True, exist_ok=True)
    out_path = case_dir / "output.csv"
    run(data_dir, out_path, requests_file, use_model=use_model, only_ids=ids, run_dir=case_dir)
    got, expected = _read_csv(out_path), _read_csv(expected_path)
    context = _context(data_dir, requests_file)
    results = []
    for request_id in sorted(got):
        # a fallback row for an unreadable request row has no parsed request to take context from
        scores = score_row(got[request_id], expected[request_id], context.get(request_id, {}))
        results.append({"case": label, "request_id": request_id, "scores": scores,
                        "got": got[request_id], "expected": {k: expected[request_id].get(k, "") for k in got[request_id]}})
    return results


def evaluate_split(split: str, use_model: bool) -> tuple[list[dict], Path]:
    run_dir = new_run_dir(f"eval-{split}")
    data = config.DEFAULT_DATA_DIR
    if split in ("dev", "heldout"):
        held = heldout_ids()
        samples = set(_read_csv(data / "sample_requests.csv"))
        ids = held if split == "heldout" else samples - held
        return _evaluate(data, "sample_requests.csv", data / "sample_requests.csv", ids, use_model, run_dir, split), run_dir
    results = []
    for case_dir in sorted(p for p in FIXTURES_DIR.iterdir() if (p / "expected_output.csv").exists()):
        results += _evaluate(case_dir, "requests.csv", case_dir / "expected_output.csv", None, use_model,
                             run_dir, case_dir.name)
    return results, run_dir


def summarize(results: list[dict]) -> dict:
    total = len(results)
    per_field = {f: sum(r["scores"][f] for r in results) for f in FIELDS}
    all_ok = sum(all(r["scores"][f] for f in FIELDS) for r in results)
    return {"rows": total, "per_field": per_field, "rows_all_fields_correct": all_ok}


def _previous_report(split: str, current: Path) -> dict | None:
    reports = sorted(p for p in config.RUNS_DIR.glob(f"*-eval-{split}/report.json") if p.parent != current)
    return json.loads(reports[-1].read_text(encoding="utf-8")) if reports else None


def _diff(previous: dict | None, results: list[dict]) -> list[str]:
    if previous is None:
        return ["no previous report for this split"]
    before = {(r["case"], r["request_id"]): r["scores"] for r in previous["results"]}
    lines = []
    for r in results:
        old = before.get((r["case"], r["request_id"]))
        if old is None:
            lines.append(f"NEW {r['case']}/{r['request_id']}")
            continue
        for f in FIELDS:
            if old.get(f) != r["scores"][f]:
                lines.append(f"{'FIXED' if r['scores'][f] else 'REGRESSED'} {r['case']}/{r['request_id']} {f}")
    return lines or ["no field changed"]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["dev", "heldout", "edge"], required=True)
    parser.add_argument("--no-model", action="store_true")
    args = parser.parse_args()
    results, run_dir = evaluate_split(args.split, use_model=not args.no_model)
    summary = summarize(results)
    previous = _previous_report(args.split, run_dir)
    diff = _diff(previous, results)
    report = {"split": args.split, "use_model": not args.no_model, "summary": summary, "diff": diff, "results": results}
    (run_dir / "report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    for r in results:
        bad = [f for f in FIELDS if not r["scores"][f]]
        if bad:
            print(f"FAIL {r['case']}/{r['request_id']}: {', '.join(bad)}")
    print("diff vs previous:", *diff, sep="\n  ")
    print(f"report: {run_dir / 'report.json'}")


if __name__ == "__main__":
    main()
