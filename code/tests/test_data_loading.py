import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from buyorwait.data_loading import DataValidationError, load_dataset
from conftest import DATASET_DIR


def test_loads_real_dataset_counts():
    ds = load_dataset(DATASET_DIR)
    assert len(ds.requests) == 250
    samples = load_dataset(DATASET_DIR, requests_file="sample_requests.csv")
    assert len(samples.requests) == 25
    blank = [e for evs in ds.events_by_user.values() for e in evs if e.amount is None]
    assert len(blank) == 16
    assert not ds.bad_rows


def test_blank_amount_is_none_not_zero():
    ds = load_dataset(DATASET_DIR)
    blank = [e for evs in ds.events_by_user.values() for e in evs if e.amount is None]
    assert all(e.amount is None for e in blank)
    assert all(e.amount != Decimal(0) for e in blank)


def test_pipe_lists_split():
    ds = load_dataset(DATASET_DIR)
    p = ds.profiles["user_02"]
    assert p.payment_methods_user_will_consider == ["partial_payment", "installments"]
    assert p.max_installment_months == 7
    assert ds.profiles["user_01"].max_installment_months is None
    assert "rent" in ds.profiles["user_01"].expense_categories_to_protect


def test_duplicate_request_id_rejected(tmp_path: Path):
    for f in DATASET_DIR.glob("*.csv"):
        shutil.copy(f, tmp_path / f.name)
    req = tmp_path / "requests.csv"
    lines = req.read_text(encoding="utf-8").splitlines()
    req.write_text("\n".join(lines + [lines[1]]) + "\n", encoding="utf-8")
    with pytest.raises(DataValidationError):
        load_dataset(tmp_path)
