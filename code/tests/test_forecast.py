from datetime import date
from decimal import Decimal

from buyorwait.cash_state import CashItem, build_cash_items
from buyorwait.forecast import (
    Forecast,
    SpendingChange,
    build_forecast,
    daily_balances,
    earliest_full_payment_date,
    is_safe,
    lowest_balance,
    max_safe_payment_today,
)
from buyorwait.recurrence import detect_series
from factories import b0_events, b0_profile, b0_request, event, monthly

RD = date(2026, 3, 10)


def _b0(extra=()):
    evs = b0_events() + list(extra)
    return build_forecast(b0_profile(), b0_request(), evs, [])[:3]


def test_b0_max_safe_today_is_20000():
    assert max_safe_payment_today(_b0()[0]) == Decimal("20000")


def test_b0_earliest_full_payment_is_0325():
    assert earliest_full_payment_date(_b0()[0], Decimal("25000")) == date(2026, 3, 25)


def test_credits_before_debits_same_day():
    fc = Forecast(Decimal("10000"), Decimal("10000"), RD, [
        CashItem(date(2026, 3, 20), Decimal("-500"), "d", "scheduled", "rent"),
        CashItem(date(2026, 3, 20), Decimal("500"), "c", "scheduled", "salary"),
    ])
    assert lowest_balance(fc, []) == Decimal("10000")
    assert is_safe(fc, [])


def test_ec12_max_safe_today_is_18000():
    pending = [
        event(date(2026, 3, 9), "3000", direction="credit", status="pending", category="shopping",
              event_type="refund", settlement=date(2026, 3, 14)),
        event(date(2026, 3, 9), "2000", status="pending", category="shopping", settlement=date(2026, 3, 12)),
    ]
    assert max_safe_payment_today(_b0(pending)[0]) == Decimal("18000")


def test_stop_change_raises_lowest_balance():
    gym = monthly(12, [(2025, 12), (2026, 1), (2026, 2)], "400", category="gym", flexibility="stoppable")
    fc, series, _ = _b0(gym)
    gym_series = next(s for s in series if s.category == "gym")
    pay = [(RD, Decimal("15000"))]
    stop = [SpendingChange("stop", gym_series, None)]
    reduce = [SpendingChange("reduce_to", gym_series, Decimal("100"), Decimal("100"))]
    # lowest point is right after the first gym debit on 03-12, before the salary on 03-25
    assert lowest_balance(fc, pay, stop) - lowest_balance(fc, pay) == Decimal("400")
    # all three projected gym debits (03-12, 04-12, 05-12) are removed or reduced
    assert daily_balances(fc, pay, stop)[-1][1] - daily_balances(fc, pay)[-1][1] == Decimal("1200")
    assert daily_balances(fc, pay, reduce)[-1][1] - daily_balances(fc, pay)[-1][1] == Decimal("900")


def test_deadline_beyond_window_uses_window():
    # Without any salary, 25,000 never becomes safe inside the 90-day window.
    evs = [e for e in b0_events() if e.category == "rent"]
    fc, _, _, _ = build_forecast(b0_profile(), b0_request(desired_completion_date=date(2026, 12, 31)), evs, [])
    assert fc.horizon_end == date(2026, 6, 7)
    assert earliest_full_payment_date(fc, Decimal("25000")) is None


def test_unsafe_baseline_gives_zero_today():
    fc = Forecast(Decimal("9000"), Decimal("10000"), RD, [])
    assert max_safe_payment_today(fc) == Decimal("0")
    assert earliest_full_payment_date(fc, Decimal("1")) is None


def test_series_detection_used_by_forecast():
    _, series, _ = _b0()
    assert {s.category for s in series} == {"rent", "salary"}
    assert detect_series(b0_events(), RD)
    assert build_cash_items(b0_events(), "ZAR", RD, []) == ([], [])


def test_stopping_one_of_two_bills_removes_only_that_bill():
    months = [(2025, 12), (2026, 1), (2026, 2)]
    cloud = monthly(5, months, "180", category="software", description="Cloud plan", flexibility="stoppable")
    books = monthly(20, months, "100", category="software", description="Accounting app", flexibility="stoppable")
    fc, series, _ = _b0(cloud + books)
    cloud_series = next(s for s in series if s.description == "Cloud plan")
    stop = [SpendingChange("stop", cloud_series, None)]
    # three cloud debits (5 Apr, 5 May, 5 Jun) are removed; the three accounting debits stay
    assert daily_balances(fc, [], stop)[-1][1] - daily_balances(fc, [])[-1][1] == Decimal("540")
