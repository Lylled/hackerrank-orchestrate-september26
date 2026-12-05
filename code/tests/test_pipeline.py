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


def _append(path: Path, line: str) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def test_unknown_credit_is_not_counted_and_does_not_force_fallback(tmp_path):
    data = _copy_b0(tmp_path)
    _append(data / "financial_events.csv", "ev_bonus,user_b0,income,Performance bonus,bonus,credit,,ZAR,"
                                           "2026-03-31,2026-03-31,scheduled,,fixed,")
    out = tmp_path / "output.csv"
    result = run(data, out, use_model=False, run_dir=tmp_path / "run")
    assert _rows(out) == _rows(B0 / "expected_output.csv")
    assert any(e.item_id == "ev_bonus" and e.reason == "uncounted_credit_unknown_amount:blank_amount"
               for e in result.review)


EUR_ROWS = [f"ev_eur_{m},user_b0,expense,Video streaming,streaming,debit,10,EUR,{d},{d},settled,,fixed,"
            for m, d in (("12", "2025-12-15"), ("01", "2026-01-15"), ("02", "2026-02-15"))]


def test_foreign_series_without_rates_takes_fallback_citing_the_projected_date(tmp_path):
    data = _copy_b0(tmp_path)
    for line in EUR_ROWS:
        _append(data / "financial_events.csv", line)
    out = tmp_path / "output.csv"
    result = run(data, out, use_model=False, run_dir=tmp_path / "run")
    row = _rows(out)[0]
    assert (row["recommended_payment_method"], row["amount_safe_to_pay"]) == ("not_recommended", "0")
    assert "video streaming due 15 March 2026" in row["decision_explanation"]
    assert any(e.item_id == "ev_eur_02" and "past amount not used" in e.reason for e in result.review)


def test_invalid_rate_row_behaves_like_a_missing_rate(tmp_path):
    data = _copy_b0(tmp_path)
    for line in EUR_ROWS:
        _append(data / "financial_events.csv", line)
    _append(data / "exchange_rates.csv", "2025-12-15,EUR,ZAR,20")
    _append(data / "exchange_rates.csv", "2026-01-15,EUR,ZAR,20")
    _append(data / "exchange_rates.csv", '2026-02-15,EUR,ZAR,"0,92"')
    out = tmp_path / "output.csv"
    result = run(data, out, use_model=False, run_dir=tmp_path / "run")
    assert _rows(out)[0]["recommended_payment_method"] != "not_recommended"
    assert any(e.item_id == "ev_eur_02" and "past amount not used" in e.reason for e in result.review)
    assert any(e.reason.startswith("invalid_input_row") for e in result.review)


GOOD_REQUEST = ('request_c0,user_b0,2026-03-10,purchase,1000,2026-04-10,false,"small"')


def _is_fallback(row: dict) -> bool:
    return (row["amount_safe_to_pay"], row["affordability_status"], row["recommended_payment_method"],
            row["payment_plan"]) == ("0", "not_affordable", "not_recommended", "none")


def test_invalid_request_row_gets_a_fallback_row_after_the_valid_rows(tmp_path):
    data = _copy_b0(tmp_path)
    _append(data / "requests.csv", 'request_bad,user_b0,2026-03-10,purchase,"12,000",2026-04-10,false,"x"')
    _append(data / "requests.csv", GOOD_REQUEST)
    out = tmp_path / "output.csv"
    result = run(data, out, use_model=False, run_dir=tmp_path / "run")
    rows = _rows(out)
    assert [r["request_id"] for r in rows] == ["request_b0", "request_c0", "request_bad"]
    assert _is_fallback(rows[2]) and "request row could not be read" in rows[2]["decision_explanation"]
    assert not _is_fallback(rows[0])
    assert any(e.request_id == "request_bad" and e.reason.startswith("invalid_input_row:requests.csv:")
               for e in result.review)


def test_invalid_event_row_sends_that_users_requests_to_fallback(tmp_path):
    data = _copy_b0(tmp_path)
    _append(data / "financial_events.csv", 'ev_bad,user_b0,expense,Car repair,transport,debit,"1,200",ZAR,'
                                           '2026-03-15,2026-03-15,scheduled,,fixed,')
    out = tmp_path / "output.csv"
    result = run(data, out, use_model=False, run_dir=tmp_path / "run")
    row = _rows(out)[0]
    assert _is_fallback(row) and "could not be read" in row["decision_explanation"]
    assert any(e.request_id == "request_b0" and e.reason.startswith("invalid_input_row:financial_events.csv:")
               for e in result.review)


def test_invalid_payment_option_sends_its_request_to_fallback(tmp_path):
    data = _copy_b0(tmp_path)
    _append(data / "request_payment_options.csv", 'payment_option_bad,request_b0,installments,"8,500",3,'
                                                   '2026-03-12,14,0,25500')
    out = tmp_path / "output.csv"
    run(data, out, use_model=False, run_dir=tmp_path / "run")
    row = _rows(out)[0]
    assert _is_fallback(row) and "payment option" in row["decision_explanation"]


def test_invalid_message_row_sends_that_users_requests_to_fallback(tmp_path):
    data = _copy_b0(tmp_path)
    _append(data / "messages.csv", 'message_bad,user_b0,,,not-a-date,employer,"Rent rises to 6000"')
    out = tmp_path / "output.csv"
    run(data, out, use_model=False, run_dir=tmp_path / "run")
    assert _is_fallback(_rows(out)[0])


def test_invalid_row_of_another_user_leaves_request_unchanged(tmp_path):
    data = _copy_b0(tmp_path)
    _append(data / "financial_events.csv", 'ev_other,user_zz,expense,Car repair,transport,debit,"1,200",ZAR,'
                                           '2026-03-15,2026-03-15,scheduled,,fixed,')
    _append(data / "messages.csv", 'message_other,user_zz,,,not-a-date,employer,"x"')
    out = tmp_path / "output.csv"
    run(data, out, use_model=False, run_dir=tmp_path / "run")
    assert _rows(out) == _rows(B0 / "expected_output.csv")


def test_invalid_then_valid_request_with_same_id_is_a_duplicate(tmp_path):
    import pytest
    from buyorwait.data_loading import DataValidationError
    data = _copy_b0(tmp_path)
    _append(data / "requests.csv", 'request_dup,user_b0,2026-03-10,purchase,"12,000",2026-04-10,false,"x"')
    _append(data / "requests.csv", 'request_dup,user_b0,2026-03-10,purchase,1000,2026-04-10,false,"x"')
    with pytest.raises(DataValidationError, match="duplicate"):
        run(data, tmp_path / "output.csv", use_model=False, run_dir=tmp_path / "run")


def test_invalid_message_then_valid_message_with_same_id_still_runs(tmp_path):
    data = _copy_b0(tmp_path)
    _append(data / "messages.csv", 'message_dup,user_zz,,,not-a-date,employer,"x"')
    _append(data / "messages.csv", 'message_dup,user_zz,,,2026-03-01T09:00:00Z,employer,"x"')
    run(data, tmp_path / "output.csv", use_model=False, run_dir=tmp_path / "run")
    assert _rows(tmp_path / "output.csv") == _rows(B0 / "expected_output.csv")


def test_only_ids_excludes_an_invalid_request_outside_the_split(tmp_path):
    data = _copy_b0(tmp_path)
    _append(data / "requests.csv", 'request_bad,user_b0,2026-03-10,purchase,"12,000",2026-04-10,false,"x"')
    out = tmp_path / "output.csv"
    run(data, out, use_model=False, only_ids={"request_b0"}, run_dir=tmp_path / "run")
    assert [r["request_id"] for r in _rows(out)] == ["request_b0"]


def test_invalid_row_in_a_differently_named_requests_file(tmp_path):
    data = _copy_b0(tmp_path)
    (data / "requests.csv").rename(data / "sample_requests.csv")
    _append(data / "sample_requests.csv", 'request_bad,user_b0,2026-03-10,purchase,"12,000",2026-04-10,false,"x"')
    out = tmp_path / "output.csv"
    run(data, out, requests_file="sample_requests.csv", use_model=False, run_dir=tmp_path / "run")
    assert [r["request_id"] for r in _rows(out)] == ["request_b0", "request_bad"]


def test_eval_scoring_handles_a_fallback_row_for_an_invalid_request(tmp_path):
    import importlib.util
    from conftest import CODE_DIR as code
    spec = importlib.util.spec_from_file_location("eval_runner", code / "evaluation" / "main.py")
    eval_runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(eval_runner)
    data = _copy_b0(tmp_path)
    _append(data / "requests.csv", 'request_bad,user_b0,2026-03-10,purchase,"12,000",2026-04-10,false,"x"')
    expected = tmp_path / "expected.csv"
    rows = _rows(B0 / "expected_output.csv")
    rows.append({**rows[0], "request_id": "request_bad"})
    with expected.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    results = eval_runner._evaluate(data, "requests.csv", expected, None, False, tmp_path / "run", "case")
    assert sorted(r["request_id"] for r in results) == ["request_b0", "request_bad"]


def _eval_runner():
    import importlib.util
    from conftest import CODE_DIR as code
    spec = importlib.util.spec_from_file_location("eval_runner", code / "evaluation" / "main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_expected(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def test_eval_accepts_the_projected_date_in_an_unconfirmed_series_fallback(tmp_path):
    data = _copy_b0(tmp_path)
    for line in EUR_ROWS:
        _append(data / "financial_events.csv", line)
    expected = tmp_path / "expected.csv"
    _write_expected(expected, _rows(B0 / "expected_output.csv"))
    results = _eval_runner()._evaluate(data, "requests.csv", expected, None, False, tmp_path / "run", "case")
    assert "due 15 March 2026" in results[0]["got"]["decision_explanation"]
    assert results[0]["scores"]["explanation_consistent"] is True


def test_eval_context_survives_a_request_without_profile(tmp_path):
    data = _copy_b0(tmp_path)
    _append(data / "requests.csv", 'request_x,user_missing,2026-03-10,purchase,100,2026-04-10,false,"?"')
    context = _eval_runner()._context(data, "requests.csv")
    assert set(context) == {"request_b0", "request_x"}


def test_overdue_scheduled_bill_without_rate_takes_fallback_citing_its_due_date(tmp_path):
    data = _copy_b0(tmp_path)
    _append(data / "financial_events.csv", "ev_old,user_b0,expense,Software licence,software,debit,40,USD,"
                                           "2026-03-05,2026-03-05,scheduled,,fixed,")
    out = tmp_path / "output.csv"
    run(data, out, use_model=False, run_dir=tmp_path / "run")
    row = _rows(out)[0]
    assert row["recommended_payment_method"] == "not_recommended"
    assert "software licence due 5 March 2026" in row["decision_explanation"]


def test_model_run_without_the_sdk_fails_before_writing(tmp_path, monkeypatch):
    import sys
    import pytest
    from buyorwait import config
    monkeypatch.setenv(config.API_KEY_ENV, "test-placeholder")
    monkeypatch.setitem(sys.modules, "anthropic", None)  # makes `import anthropic` fail
    out = tmp_path / "output.csv"
    with pytest.raises(RuntimeError, match="anthropic"):
        run(B0, out, use_model=True, run_dir=tmp_path / "run")
    assert not out.exists()
