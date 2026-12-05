"""Daily balance simulation over the 90-day window (spec: 90-Day Safety Check).

Within one day all credits are applied before debits and payments (DECISIONS.md:
same-day ordering), so the end-of-day balance is the lowest balance of that day.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from buyorwait import config
from buyorwait.cash_state import CashItem, UnknownAmount, build_cash_items
from buyorwait.money import floor_cents
from buyorwait.evidence_application import Fact, apply_evidence
from buyorwait.recurrence import Series, detect_series
from buyorwait.schemas import Event, ExchangeRate, Profile, Request

Payment = tuple[date, Decimal]


@dataclass(frozen=True)
class SpendingChange:
    action: Literal["stop", "reduce_to"]
    series: Series
    new_amount: Decimal | None  # set for reduce_to: the event-currency amount shown in the output
    new_amount_home: Decimal | None = None  # set for reduce_to: the same in home currency, for the forecast

    def applies_to(self, item: CashItem) -> bool:
        return item.kind == "projected" and item.series_key == self.series.key


@dataclass
class Forecast:
    start_balance: Decimal
    minimum: Decimal
    request_date: date
    items: list[CashItem] = field(default_factory=list)

    @property
    def horizon_end(self) -> date:
        return self.request_date + timedelta(days=config.FORECAST_DAYS - 1)


def _changed_amount(item: CashItem, changes: list[SpendingChange]) -> Decimal | None:
    """Amount after spending changes; None when the item is stopped."""
    for change in changes:
        if change.applies_to(item):
            if change.action == "stop":
                return None
            return -min(-item.amount, change.new_amount_home or Decimal(0))
    return item.amount


def daily_balances(fc: Forecast, payments: list[Payment], changes: list[SpendingChange] | None = None) -> list[tuple[date, Decimal]]:
    """End-of-day balance for every day of the window (credits first, then debits/payments)."""
    deltas: dict[date, Decimal] = defaultdict(Decimal)
    for item in fc.items:
        amount = _changed_amount(item, changes or [])
        if amount is not None and fc.request_date <= item.on <= fc.horizon_end:
            deltas[item.on] += amount
    for on, amount in payments:
        if fc.request_date <= on <= fc.horizon_end:
            deltas[on] -= amount
    balance = fc.start_balance
    out = []
    day = fc.request_date
    while day <= fc.horizon_end:
        balance += deltas.get(day, Decimal(0))
        out.append((day, balance))
        day += timedelta(days=1)
    return out


def lowest_balance(fc: Forecast, payments: list[Payment], changes: list[SpendingChange] | None = None) -> Decimal:
    return min(b for _, b in daily_balances(fc, payments, changes))


def is_safe(fc: Forecast, payments: list[Payment], changes: list[SpendingChange] | None = None) -> bool:
    return lowest_balance(fc, payments, changes) >= fc.minimum


def max_safe_payment_today(fc: Forecast) -> Decimal:
    """Largest payment on request_date that keeps every later day at or above the minimum."""
    return max(Decimal(0), floor_cents(lowest_balance(fc, []) - fc.minimum))


def earliest_full_payment_date(fc: Forecast, amount: Decimal) -> date | None:
    """First day in the window where one payment of `amount` passes the safety check
    (no spending changes)."""
    balances = daily_balances(fc, [])
    if min(b for _, b in balances) < fc.minimum:
        return None
    # suffix minimum: lowest balance from day i to the end of the window
    suffix: list[Decimal] = [Decimal(0)] * len(balances)
    running = balances[-1][1]
    for i in range(len(balances) - 1, -1, -1):
        running = min(running, balances[i][1])
        suffix[i] = running
    for i, (day, _) in enumerate(balances):
        if suffix[i] - amount >= fc.minimum:
            return day
    return None


def _unconverted_notes(series: list[Series], request_date: date) -> list[str]:
    """One review note per past row whose amount could not be converted and was not filled by evidence.
    A scheduled row due on or after request_date is not past (it is an unknown amount in the window
    instead); an overdue scheduled row, dated before request_date, is noted because it falls before
    the window and this note is its only trace."""
    notes = []
    for s in series:
        for e in s.events:
            is_past = e.status == "settled" or e.cash_date < request_date
            if is_past and e.event_id in s.unconverted_event_ids and e.event_id not in s.home_amounts:
                notes.append(f"{e.event_id}: no exchange rate for {e.currency} on {e.cash_date}; past amount not used")
    return notes


def build_forecast(
    profile: Profile, request: Request, events: list[Event], rates: list[ExchangeRate], facts: list[Fact] | None = None
) -> tuple[Forecast, list[Series], list[UnknownAmount], list[str]]:
    """Cash items from event rows, amended by evidence, plus projections of detected recurring series.
    The last element holds review notes about evidence that was not applied."""
    items, unknown = build_cash_items(events, profile.home_currency, request.request_date, rates)
    series = detect_series(events, request.request_date, profile.home_currency, rates)
    items, series, unknown, notes = apply_evidence(items, series, unknown, facts or [], request,
                                                   profile.home_currency, rates, {e.event_id: e for e in events})
    notes = notes + _unconverted_notes(series, request.request_date)
    fc = Forecast(profile.current_available_balance, profile.minimum_balance_to_keep, request.request_date, items)
    return fc, series, unknown, notes
