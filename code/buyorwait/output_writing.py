"""Validate and write output.csv and the review file (guidelines: validate before saving; T4)."""
import csv
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from buyorwait.schemas import AFFORDABILITY_STATUSES, OUTPUT_COLUMNS, PAYMENT_METHODS, OutputRow

FORMULA_PREFIXES = ("=", "+", "-", "@")  # T4: spreadsheet formula injection
_PLAN_RE = re.compile(r"^\d{4}-\d{2}-\d{2}:\d+(\.\d{1,2})?(\|\d{4}-\d{2}-\d{2}:\d+(\.\d{1,2})?)*$")
_CHANGE_RE = re.compile(r"^(stop:[\w-]+|reduce_to:[\w-]+:\d+(\.\d{1,2})?)$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class OutputValidationError(Exception):
    """The output would break the submission contract; nothing is written."""


@dataclass
class ReviewEntry:
    request_id: str | None
    item_id: str | None
    reason: str


def _row_problems(row: OutputRow, requested: Decimal) -> list[str]:
    problems = []
    if row.affordability_status not in AFFORDABILITY_STATUSES:
        problems.append(f"unknown affordability_status {row.affordability_status!r}")
    if row.recommended_payment_method not in PAYMENT_METHODS:
        problems.append(f"unknown recommended_payment_method {row.recommended_payment_method!r}")
    try:
        amount = Decimal(row.amount_safe_to_pay)
        if not Decimal(0) <= amount <= requested:
            problems.append("amount_safe_to_pay outside 0..requested_amount")
    except InvalidOperation:
        problems.append("amount_safe_to_pay is not a number")
    if row.payment_plan != "none" and not _PLAN_RE.match(row.payment_plan):
        problems.append("payment_plan format")
    if row.spending_changes_needed != "none":
        parts = row.spending_changes_needed.split("|")
        if len(parts) > 3 or not all(_CHANGE_RE.match(p) for p in parts):
            problems.append("spending_changes_needed format")
    if row.earliest_date_for_full_payment and not _DATE_RE.match(row.earliest_date_for_full_payment):
        problems.append("earliest_date_for_full_payment format")
    if not row.decision_explanation.strip():
        problems.append("empty decision_explanation")
    return problems


def neutralize(cell: str) -> str:
    return "'" + cell if cell.startswith(FORMULA_PREFIXES) else cell


def write_output(rows: list[OutputRow], path: Path, requested: dict[str, Decimal]) -> None:
    """Write output.csv only when every request has exactly one valid row."""
    ids = [r.request_id for r in rows]
    if len(ids) != len(set(ids)):
        raise OutputValidationError("duplicate request_id in output")
    if set(ids) != set(requested):
        raise OutputValidationError(f"output ids differ from requests: missing {sorted(set(requested) - set(ids))[:5]}")
    for row in rows:
        problems = _row_problems(row, requested[row.request_id])
        if problems:
            raise OutputValidationError(f"{row.request_id}: {problems}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(OUTPUT_COLUMNS)
        for row in rows:
            writer.writerow([neutralize(cell) for cell in row.as_list()])


def write_review(entries: list[ReviewEntry], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["request_id", "item_id", "reason"])
        for e in entries:
            writer.writerow([neutralize(e.request_id or ""), neutralize(e.item_id or ""), neutralize(e.reason)])
