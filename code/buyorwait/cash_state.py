"""Turn event rows into future cash movements (spec: 90-Day Safety Check, AGENTS.md 6.1/6.3).

Settled rows on or before request_date are history: they are already in
current_available_balance and are never applied again. Only rows that will still move
money from request_date on become CashItems.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from buyorwait.money import convert
from buyorwait.schemas import Event, ExchangeRate

CashKind = Literal["settled", "pending_debit", "scheduled", "projected", "evidence"]


@dataclass(frozen=True)
class CashItem:
    on: date
    amount: Decimal  # signed, home currency: credits > 0, debits < 0
    event_id: str
    kind: CashKind
    category: str
    description: str = ""
    series_key: tuple[str, str, str] | None = None  # set for projected items (recurrence.Series.key)


@dataclass(frozen=True)
class UnknownAmount:
    event_id: str
    reason: Literal["blank_amount", "no_exchange_rate"]
    on: date
    description: str
    direction: str = "debit"
    category: str = ""
    currency: str | None = None  # the event's currency, used when evidence gives none
    rate_date: date | None = None  # settlement date: the dated rate to convert at (AGENTS.md 6.1)
    projected: bool = False  # a future occurrence of a recurring series, not an event row

    @property
    def conversion_date(self) -> date:
        return self.rate_date or self.on


def _is_duplicate(row: Event, by_id: dict[str, Event]) -> bool:
    """A pending row linked to a settled row with the same direction and amount repeats it."""
    earlier = by_id.get(row.linked_event_id or "")
    return (
        row.status == "pending"
        and earlier is not None
        and earlier.status == "settled"
        and earlier.direction == row.direction
        and earlier.amount == row.amount
    )


def build_cash_items(
    events: list[Event], home_ccy: str, request_date: date, rates: list[ExchangeRate]
) -> tuple[list[CashItem], list[UnknownAmount]]:
    """Rules in order: drop failed/cancelled/unrealized/non-cash rows and pending credits
    (spec: ignore pending credits, failed or cancelled transactions, unrealized investments);
    drop duplicates; reserve pending debits on request_date (6.3: reserve pending debits);
    scheduled rows and settled rows dated after request_date count on their settlement date; an
    overdue scheduled debit (dated before request_date) is reserved on request_date, an overdue
    scheduled credit is not counted.
    Blank amounts or missing rates become UnknownAmount (never zero)."""
    by_id = {e.event_id: e for e in events}
    items: list[CashItem] = []
    unknown: list[UnknownAmount] = []
    for row in events:
        if row.status in ("failed", "cancelled", "unrealized") or row.direction == "non_cash":
            continue
        if row.status == "pending" and row.direction == "credit":
            continue
        if _is_duplicate(row, by_id):
            continue
        if row.status == "settled" and row.cash_date <= request_date:
            continue
        overdue = row.status == "scheduled" and row.cash_date < request_date
        if overdue and row.direction == "credit":
            continue  # an overdue credit has not arrived: not counted until it settles
        if row.status == "pending":
            on, kind = request_date, "pending_debit"
        elif overdue:
            on, kind = request_date, "scheduled"  # an overdue bill is still owed: reserved today
        else:
            on, kind = row.cash_date, ("scheduled" if row.status == "scheduled" else "settled")
        if row.amount is None:
            unknown.append(UnknownAmount(row.event_id, "blank_amount", on, row.description, row.direction, row.category,
                                         row.currency, row.cash_date))
            continue
        amount = convert(row.amount, row.currency, home_ccy, row.cash_date, rates)
        if amount is None:
            unknown.append(UnknownAmount(row.event_id, "no_exchange_rate", on, row.description, row.direction,
                                         row.category, row.currency, row.cash_date))
            continue
        sign = Decimal(1) if row.direction == "credit" else Decimal(-1)
        items.append(CashItem(on, sign * amount, row.event_id, kind, row.category, row.description))
    return items, unknown
