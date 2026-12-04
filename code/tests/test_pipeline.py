import csv
import shutil
from pathlib import Path

from buyorwait.pipeline import run
from conftest import CODE_DIR

B0 = CODE_DIR / "tests" / "fixtures" / "B0"


def _rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _copy_b0(tmp_path: Path) -> Path:
    target = tmp_path / "data"
    shutil.copytree(B0, target)
    return target


def test_b0_fixture_end_to_end_no_model(tmp_path):
    out = tmp_path / "output.csv"
    run(B0, out, use_model=False, run_dir=tmp_path / "run")
    assert _rows(out) == _rows(B0 / "expected_output.csv")


def test_missing_rate_triggers_fallback_row(tmp_path):
    data = _copy_b0(tmp_path)
    with (data / "financial_events.csv").open("a", encoding="utf-8") as handle:
        handle.write("ev_usd,user_b0,expense,Software licence,shopping,debit,50,USD,2026-03-09,2026-03-20,"
                     "scheduled,,fixed,\n")
    out = tmp_path / "output.csv"
    result = run(data, out, use_model=False, run_dir=tmp_path / "run")
    row = _rows(out)[0]
    assert (row["amount_safe_to_pay"], row["affordability_status"], row["recommended_payment_method"],
            row["payment_plan"]) == ("0", "not_affordable", "not_recommended", "none")
    assert "software licence" in row["decision_explanation"]
    assert any(e.item_id == "ev_usd" and "no_exchange_rate" in e.reason for e in result.review)


def test_one_bad_request_does_not_stop_run(tmp_path):
    data = _copy_b0(tmp_path)
    with (data / "requests.csv").open("a", encoding="utf-8") as handle:
        handle.write('request_x,user_missing,2026-03-10,purchase,100,2026-04-10,false,"?"\n')
    out = tmp_path / "output.csv"
    result = run(data, out, use_model=False, run_dir=tmp_path / "run")
    rows = _rows(out)
    assert [r["request_id"] for r in rows] == ["request_b0", "request_x"]
    assert rows[0]["recommended_payment_method"] == "wait"
    assert rows[1]["recommended_payment_method"] == "not_recommended"
    assert any(e.request_id == "request_x" for e in result.review)


def test_pending_unconfirmed_bill_cites_its_own_due_date(tmp_path):
    data = _copy_b0(tmp_path)
    with (data / "financial_events.csv").open("a", encoding="utf-8") as handle:
        handle.write("ev_bill,user_b0,expense,Water bill,utilities,debit,,ZAR,2026-03-02,2026-03-14,pending,,fixed,\n")
    out = tmp_path / "output.csv"
    run(data, out, use_model=False, run_dir=tmp_path / "run")
    explanation = _rows(out)[0]["decision_explanation"]
    assert "14 March 2026" in explanation and "10 March 2026" not in explanation


def test_model_run_without_api_key_fails_before_writing(tmp_path, monkeypatch):
    import pytest
    from buyorwait import config
    monkeypatch.delenv(config.API_KEY_ENV, raising=False)
    out = tmp_path / "output.csv"
    with pytest.raises(RuntimeError, match=config.API_KEY_ENV):
        run(B0, out, use_model=True, run_dir=tmp_path / "run")
    assert not out.exists()


def test_one_failing_extraction_does_not_break_the_run(tmp_path):
    from buyorwait.data_loading import load_dataset
    from buyorwait.pipeline import extract_all

    class Exploding:
        def extract(self, *args, **kwargs):
            raise OSError("unreadable")

    data = _copy_b0(tmp_path)
    with (data / "messages.csv").open("a", encoding="utf-8") as handle:
        handle.write("message_x,user_b0,request_b0,,2026-03-05T09:00:00Z,bank,Statement ready.\n")
    ds = load_dataset(data, "requests.csv")
    assert extract_all(ds, ds.requests, Exploding()) == {"message_x": None}
