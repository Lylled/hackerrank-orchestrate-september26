from datetime import date, timedelta
from decimal import Decimal

from buyorwait.cash_state import CashItem
from buyorwait.recurrence import detect_series, project_all
from factories import b0_events, event, monthly

RD = date(2026, 3, 10)
HORIZON = 90


def _proj(events, existing=()):
    return [(i.on, i.amount) for i in project_all(detect_series(events, RD), RD, HORIZON, list(existing))]


def test_b0_projects_rent_and_salary():
    got = _proj(b0_events())
    assert got == [
        (date(2026, 3, 25), Decimal("12000")),
        (date(2026, 4, 1), Decimal("-5000")),
        (date(2026, 4, 25), Decimal("12000")),
        (date(2026, 5, 1), Decimal("-5000")),
        (date(2026, 5, 25), Decimal("12000")),
        (date(2026, 6, 1), Decimal("-5000")),
    ]


def test_ec10_single_salary_not_projected():
    evs = [e for e in b0_events() if e.category == "rent"]
    evs += [event(date(2026, 2, 25), "12000", direction="credit", category="salary")]
    assert all(a < 0 for _, a in _proj(evs))


def test_two_salaries_are_enough():
    evs = monthly(25, [(2026, 1), (2026, 2)], "12000", direction="credit", category="salary")
    assert _proj(evs)[0] == (date(2026, 3, 25), Decimal("12000"))


def test_ec11_lowest_recent_salary():
    evs = [event(date(2025, 12, 25), "12000", direction="credit", category="salary"),
           event(date(2026, 1, 25), "11400", direction="credit", category="salary"),
           event(date(2026, 2, 25), "12600", direction="credit", category="salary")]
    assert _proj(evs)[0] == (date(2026, 3, 25), Decimal("11400"))


def test_c1_variable_debit_uses_recent_max():
    amounts = ["700", "950", "820", "610"]
    evs = [event(date(2026, 2, 9) + timedelta(days=7 * k), a, category="groceries",
                 description=f"Shop {k}") for k, a in enumerate(amounts)]
    got = _proj(evs)
    assert got[0] == (date(2026, 3, 16), Decimal("-950"))
    assert {a for _, a in got} == {Decimal("-950")}
    assert len(got) == 12  # weekly 03-16..06-01 inside the window ending 06-07


def test_irregular_series_not_projected():
    evs = [event(date(2026, 1, 3), "100", category="shopping"),
           event(date(2026, 1, 19), "100", category="shopping"),
           event(date(2026, 2, 27), "100", category="shopping")]
    assert _proj(evs) == []


def test_ended_series_not_projected():
    evs = monthly(5, [(2025, 9), (2025, 10), (2025, 11), (2025, 12)], "300", category="gym")
    assert _proj(evs) == []


def test_several_days_per_month_detected():
    evs = []
    for y, m in [(2025, 11), (2025, 12), (2026, 1), (2026, 2)]:
        evs += [event(date(y, m, d), "500", direction="credit", category="salary") for d in (4, 11, 18, 25)]
    evs += [event(date(2026, 3, 4), "500", direction="credit", category="salary")]
    got = _proj(evs)
    assert got[:3] == [(date(2026, 3, 11), Decimal("500")), (date(2026, 3, 18), Decimal("500")),
                       (date(2026, 3, 25), Decimal("500"))]


def test_one_off_row_falls_back_to_description_series():
    evs = monthly(15, [(2025, 12), (2026, 1), (2026, 2)], "9000", direction="credit", category="salary",
                  description="Payroll credit")
    evs += [event(date(2026, 2, 20), "3000", direction="credit", category="salary", description="Arrears")]
    assert _proj(evs)[0] == (date(2026, 3, 15), Decimal("9000"))


def test_refunds_never_projected():
    evs = monthly(5, [(2025, 12), (2026, 1), (2026, 2), (2026, 3)], "50", direction="credit",
                  category="shopping", event_type="refund")
    assert _proj(evs) == []


def test_scheduled_row_replaces_projection():
    scheduled = CashItem(date(2026, 3, 26), Decimal("12500"), "ev_s", "scheduled", "salary")
    got = _proj(b0_events(), [scheduled])
    assert (date(2026, 3, 25), Decimal("12000")) not in got
    assert (date(2026, 4, 25), Decimal("12000")) in got


def test_no_recent_history_projects_nothing():
    old = monthly(1, [(2025, 1), (2025, 2), (2025, 3), (2025, 4)], "5000", category="rent")
    assert _proj(old) == []
    assert _proj([]) == []


def test_series_metadata_for_spending_changes():
    evs = monthly(13, [(2025, 12), (2026, 1), (2026, 2)], "306.9", category="delivery_membership",
                  flexibility="stoppable")
    series = detect_series(evs, RD)
    assert len(series) == 1
    assert series[0].latest_event_id == evs[-1].event_id and series[0].flexibility == "stoppable"
