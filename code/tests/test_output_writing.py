import csv
from decimal import Decimal

import pytest

from buyorwait.output_writing import OutputValidationError, ReviewEntry, write_output, write_review
from buyorwait.schemas import OUTPUT_COLUMNS, OutputRow


def _row(**kw):
    values = dict(request_id="r1", amount_safe_to_pay="20000", affordability_status="affordable_later",
                  recommended_payment_method="wait", payment_plan="2026-03-25:25000",
                  earliest_date_for_full_payment="2026-03-25", spending_changes_needed="none",
                  decision_explanation="Wait until 25 March 2026.")
    values.update(kw)
    return OutputRow(**values)


REQ = {"r1": Decimal("25000")}


def test_column_order_exact(tmp_path):
    path = tmp_path / "out.csv"
    write_output([_row()], path, REQ)
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == OUTPUT_COLUMNS and rows[1][0] == "r1"


def test_ec14_formula_neutralized(tmp_path):
    path = tmp_path / "out.csv"
    write_output([_row(decision_explanation='=HYPERLINK("x")')], path, REQ)
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows[0]["decision_explanation"] == "'=HYPERLINK(\"x\")"


def test_write_rejects_unknown_label(tmp_path):
    with pytest.raises(OutputValidationError):
        write_output([_row(affordability_status="maybe")], tmp_path / "o.csv", REQ)


def test_write_rejects_missing_request(tmp_path):
    with pytest.raises(OutputValidationError):
        write_output([_row()], tmp_path / "o.csv", {"r1": Decimal(1), "r2": Decimal(1)})


def test_write_rejects_amount_above_request(tmp_path):
    with pytest.raises(OutputValidationError):
        write_output([_row(amount_safe_to_pay="30000")], tmp_path / "o.csv", REQ)


def test_write_rejects_bad_plan_format(tmp_path):
    with pytest.raises(OutputValidationError):
        write_output([_row(payment_plan="2026/03/25:25000")], tmp_path / "o.csv", REQ)


def test_review_file(tmp_path):
    path = tmp_path / "review.csv"
    write_review([ReviewEntry("r1", "image_05", "image_unreadable")], path)
    assert "image_unreadable" in path.read_text(encoding="utf-8")
