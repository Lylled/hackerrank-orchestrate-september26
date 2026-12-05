from datetime import date
from decimal import Decimal

from buyorwait.cash_state import build_cash_items
from buyorwait.schemas import ExchangeRate
from factories import event

RD = date(2026, 3, 10)


def test_ec12_pending_credit_ignored_pending_debit_reserved():
    evs = [
        event(date(2026, 3, 9), "3000", direction="credit", status="pending", category="shopping",
              event_type="refund", settlement=date(2026, 3, 14)),
        event(date(2026, 3, 9), "2000", status="pending", category="shopping", settlement=date(2026, 3, 12)),
    ]
    items, unknown = build_cash_items(evs, "ZAR", RD, [])
    assert [(i.on, i.amount, i.kind) for i in items] == [(RD, Decimal("-2000"), "pending_debit")]
    assert unknown == []


def test_failed_cancelled_unrealized_dropped():
    evs = [
        event(date(2026, 3, 9), "100", status="failed"),
        event(date(2026, 3, 9), "100", status="cancelled"),
        event(date(2026, 3, 9), "100", status="unrealized", direction="non_cash", category="investment"),
    ]
    assert build_cash_items(evs, "ZAR", RD, []) == ([], [])


def test_settled_history_not_applied_again():
    assert build_cash_items([event(date(2026, 3, 1), "5000")], "ZAR", RD, []) == ([], [])


def test_linked_pending_duplicate_dropped():
    settled = event(date(2026, 3, 8), "450", category="shopping")
    dup = event(date(2026, 3, 9), "450", status="pending", category="shopping", linked=settled.event_id,
                settlement=date(2026, 3, 11))
    assert build_cash_items([settled, dup], "ZAR", RD, []) == ([], [])


def test_scheduled_credit_on_settlement_date():
    sal = event(date(2026, 3, 15), "12000", direction="credit", status="scheduled", category="salary",
                settlement=date(2026, 3, 16))
    items, _ = build_cash_items([sal], "ZAR", RD, [])
    assert [(i.on, i.amount, i.kind) for i in items] == [(date(2026, 3, 16), Decimal("12000"), "scheduled")]


def test_scheduled_retry_of_failed_payment_counts():
    failed = event(date(2026, 3, 6), "800", status="failed", category="utilities")
    retry = event(date(2026, 3, 10), "800", status="scheduled", category="utilities",
                  linked=failed.event_id, settlement=date(2026, 3, 14))
    items, _ = build_cash_items([failed, retry], "ZAR", RD, [])
    assert [(i.on, i.amount) for i in items] == [(date(2026, 3, 14), Decimal("-800"))]


def test_foreign_scheduled_converted():
    rates = [ExchangeRate(rate_date=date(2026, 3, 15), from_currency="USD", to_currency="ZAR", rate=Decimal("18.5"))]
    sal = event(date(2026, 3, 15), "100", direction="credit", status="scheduled", category="salary", currency="USD")
    items, unknown = build_cash_items([sal], "ZAR", RD, rates)
    assert items[0].amount == Decimal("1850.00") and unknown == []


def test_foreign_without_rate_is_unknown():
    sal = event(date(2026, 3, 15), "100", direction="credit", status="scheduled", category="salary", currency="USD")
    items, unknown = build_cash_items([sal], "ZAR", RD, [])
    assert items == [] and unknown[0].event_id == sal.event_id and unknown[0].reason == "no_exchange_rate"


def test_blank_amount_reported_unknown():
    bill = event(date(2026, 3, 9), None, status="scheduled", category="rent", settlement=date(2026, 3, 16))
    items, unknown = build_cash_items([bill], "ZAR", RD, [])
    assert items == []
    assert unknown[0].event_id == bill.event_id and unknown[0].reason == "blank_amount"


def test_overdue_scheduled_debit_is_reserved_on_request_date():
    usd = [ExchangeRate(rate_date=date(2026, 3, 5), from_currency="USD", to_currency="ZAR", rate=Decimal("18"))]
    evs = [event(date(2026, 3, 5), "40", status="scheduled", category="software", currency="USD")]
    items, unknown = build_cash_items(evs, "ZAR", RD, usd)
    assert [(i.on, i.amount) for i in items] == [(RD, Decimal("-720"))]
    assert unknown == []


def test_overdue_scheduled_credit_is_not_counted():
    evs = [event(date(2026, 3, 5), "900", direction="credit", status="scheduled", category="refund_due")]
    assert build_cash_items(evs, "ZAR", RD, []) == ([], [])


def test_overdue_scheduled_debit_without_rate_is_unknown_on_request_date():
    evs = [event(date(2026, 3, 5), "40", status="scheduled", category="software", currency="USD",
                 event_id="ev_overdue")]
    _, unknown = build_cash_items(evs, "ZAR", RD, [])
    assert [(u.event_id, u.on, u.rate_date) for u in unknown] == [("ev_overdue", RD, date(2026, 3, 5))]
