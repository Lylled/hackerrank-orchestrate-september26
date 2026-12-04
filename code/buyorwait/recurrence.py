"""Recurrence detection and 90-day projection (DECISIONS.md: forecasting A1, B1, C1; OD-2).

Series are found in two passes over settled history plus scheduled rows, using each row's
event_date (the due date; a late settlement does not change the schedule):
1. per (category, direction): spending in one category often has varying merchant names,
   so a weekly grocery habit only shows as regular at category level;
2. per (category, description, direction) for groups whose category as a whole is not
   regular (e.g. a payroll series next to a one-off arrears payment).
"""
from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from statistics import median, median_high
from typing import Literal

from buyorwait import config
from buyorwait.cash_state import CashItem
from buyorwait.money import convert
from buyorwait.schemas import Event, ExchangeRate

Cadence = int | Literal["monthly"]  # a fixed gap in days, or the same day of every month
SALARY_CATEGORY = "salary"
NOT_RECURRING_TYPES = {"refund", "investment_sale", "investment_valuation"}  # spec: refunds are not recurring


@dataclass
class Series:
    key: tuple[str, str, str]  # (category, description, direction); description "" = whole category
    events: list[Event]
    cadence: Cadence
    anchors: list[date]  # last occurrence; projection continues from here
    latest_event_id: str
    flexibility: str
    minimum_allowed_amount: Decimal | None
    home_amounts: dict[str, Decimal] = field(default_factory=dict)  # event_id -> amount in home currency
    # Set only by evidence_application: amended amounts (effective date, unsigned home amount) and an end date.
    amount_changes: list[tuple[date, Decimal]] = field(default_factory=list)
    ends_on: date | None = None

    def amount_on(self, on: date, base: Decimal) -> Decimal:
        applicable = [amount for since, amount in sorted(self.amount_changes) if since <= on]
        return applicable[-1] if applicable else base

    @property
    def category(self) -> str:
        return self.key[0]

    @property
    def description(self) -> str:
        return self.events[-1].description

    @property
    def is_credit(self) -> bool:
        return self.key[2] == "credit"


def _history(events: list[Event], request_date: date) -> list[Event]:
    """Occurrences that show a pattern: settled rows up to request_date plus scheduled rows
    (confirmed future occurrences such as the next confirmed salary)."""
    return sorted(
        (
            e
            for e in events
            if ((e.status == "settled" and e.cash_date <= request_date) or e.status == "scheduled")
            and e.direction in ("debit", "credit")
            and e.event_type not in NOT_RECURRING_TYPES
        ),
        key=lambda e: (e.event_date, e.event_id),
    )


def _min_occurrences(category: str, direction: str) -> int:
    if category == SALARY_CATEGORY and direction == "credit":
        return config.MIN_OCCURRENCES_SALARY
    return config.MIN_OCCURRENCES_EXPENSE


def _cadence_days(cadence: Cadence) -> int:
    return config.MONTH_DAYS if cadence == "monthly" else cadence


def _tolerance(cadence: Cadence) -> int:
    return config.MONTHLY_TOLERANCE_DAYS if cadence == "monthly" else config.FIXED_GAP_TOLERANCE_DAYS


def _fixed_gap_cadence(dates: list[date]) -> int | None:
    """The gap in days when every gap is within tolerance of the median gap, else None."""
    gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
    if not gaps:
        return None
    step = round(median(gaps))
    if not config.FIXED_GAP_MIN_DAYS <= step <= config.FIXED_GAP_MAX_DAYS:
        return None
    return step if all(abs(g - step) <= config.FIXED_GAP_TOLERANCE_DAYS for g in gaps) else None


def _month_index(d: date) -> int:
    return d.year * 12 + d.month


def _monthly_clusters(events: list[Event], min_count: int) -> list[list[Event]] | None:
    """Split events into day-of-month clusters; each must occur once per consecutive month.
    Returns the clusters (each sorted by date), or None when the events are not monthly."""
    tol = config.MONTHLY_TOLERANCE_DAYS
    clusters: list[list[Event]] = []
    for e in sorted(events, key=lambda x: (x.event_date.day, x.event_date)):
        if clusters and e.event_date.day - clusters[-1][0].event_date.day <= tol:
            clusters[-1].append(e)
        else:
            clusters.append([e])
    for cluster in clusters:
        cluster.sort(key=lambda x: (x.event_date, x.event_id))
        months = [_month_index(x.event_date) for x in cluster]
        if len(cluster) < min_count or any(b - a != 1 for a, b in zip(months, months[1:])):
            return None
    return clusters


def _is_active(last: date, cadence: Cadence, request_date: date) -> bool:
    return (request_date - last).days <= _cadence_days(cadence) * config.ACTIVE_WITHIN_CADENCES


def _make_series(key: tuple[str, str, str], events: list[Event], cadence: Cadence) -> Series:
    latest = events[-1]
    return Series(key, events, cadence, [latest.event_date], latest.event_id, latest.flexibility,
                  latest.minimum_allowed_amount)


def _detect_group(events: list[Event], key: tuple[str, str, str], request_date: date) -> list[Series] | None:
    """Series for one group, or None when the group is not regular. A monthly group with several
    day-of-month clusters (e.g. two pay days) gives one series per cluster that is still active."""
    category, description, direction = key
    min_count = _min_occurrences(category, direction)
    if len(events) < min_count:
        return None
    cadence = _fixed_gap_cadence([e.event_date for e in events])
    if cadence:
        return [_make_series(key, events, cadence)] if _is_active(events[-1].event_date, cadence, request_date) else []
    clusters = _monthly_clusters(events, min_count)
    if clusters is None:
        return None
    if len(clusters) == 1:
        sub_keys = [key]
    else:
        sub_keys = [(category, f"{description}@day{c[0].event_date.day}", direction) for c in clusters]
    return [_make_series(k, c, "monthly") for k, c in zip(sub_keys, clusters)
            if _is_active(c[-1].event_date, "monthly", request_date)]


def _home_amounts(events: list[Event], home_ccy: str | None, rates: list[ExchangeRate]) -> dict[str, Decimal]:
    """Amounts in the home currency at each row's own settlement-date rate; rows without an amount
    or a rate are left out (never treated as zero)."""
    out = {}
    for e in events:
        if e.amount is None:
            continue
        value = e.amount if home_ccy is None else convert(e.amount, e.currency, home_ccy, e.cash_date, rates)
        if value is not None:
            out[e.event_id] = value
    return out


def detect_series(events: list[Event], request_date: date, home_ccy: str | None = None,
                  rates: list[ExchangeRate] | None = None) -> list[Series]:
    """home_ccy None means amounts are already in the home currency (no conversion)."""
    history = _history(events, request_date)
    amounts = _home_amounts(history, home_ccy, rates or [])
    by_category: dict[tuple[str, str], list[Event]] = defaultdict(list)
    for e in history:
        by_category[(e.category, e.direction)].append(e)
    found: list[Series] = []
    for (category, direction), group in by_category.items():
        whole = _detect_group(group, (category, "", direction), request_date)
        if whole is not None:
            found.extend(whole)
            continue
        by_description: dict[str, list[Event]] = defaultdict(list)
        for e in group:
            by_description[e.description].append(e)
        for description, sub in by_description.items():
            found.extend(_detect_group(sub, (category, description, direction), request_date) or [])
    for s in found:
        s.home_amounts = {e.event_id: amounts[e.event_id] for e in s.events if e.event_id in amounts}
    return sorted(found, key=lambda s: s.key)


def _recent_amounts(series: Series, request_date: date) -> list[Decimal]:
    start = request_date - timedelta(days=config.RECENT_WINDOW_DAYS)
    return [series.home_amounts[e.event_id] for e in series.events
            if e.event_id in series.home_amounts and e.event_date > start]


def projected_amount(series: Series, request_date: date) -> Decimal | None:
    """B1: salary uses the lowest recent amount, and variable pay is not projected; C1: debits use
    the upper median of recent amounts (a real past amount, never below the median; owner's choice
    over the highest amount, which was stricter than the samples' answers)."""
    amounts = _recent_amounts(series, request_date)
    if not amounts:
        return None
    if not series.is_credit:
        return median_high(amounts)
    if (len(amounts) >= config.INCOME_STABILITY_MIN_AMOUNTS
            and max(amounts) > min(amounts) * config.INCOME_STABILITY_RATIO):
        return None
    return min(amounts)


def add_months(anchor: date, months: int) -> date:
    index = anchor.month - 1 + months
    year, month = anchor.year + index // 12, index % 12 + 1
    return date(year, month, min(anchor.day, monthrange(year, month)[1]))


def _occurrences(series: Series, start: date, end: date) -> list[date]:
    out: list[date] = []
    for anchor in series.anchors:
        k = 1
        while True:
            if series.cadence == "monthly":
                d = add_months(anchor, k)
            else:
                d = anchor + timedelta(days=series.cadence * k)
            if d > end:
                break
            if d >= start:
                out.append(d)
            k += 1
    return sorted(out)


def _covered(series: Series, on: date, existing: list[CashItem]) -> bool:
    """A scheduled or pending row of the same category and direction near the projected date
    already represents this occurrence, so it is not counted twice."""
    tol = _tolerance(series.cadence)
    return any(
        item.category == series.category
        and (item.amount > 0) == series.is_credit
        and abs((item.on - on).days) <= tol
        for item in existing
    )


def project(series: Series, request_date: date, horizon_days: int, existing: list[CashItem]) -> list[CashItem]:
    """Project the series over [request_date, request_date + horizon_days - 1]. Debits may fall
    on request_date itself; credits only after it (financially safer interpretation)."""
    if series.is_credit and series.category != SALARY_CATEGORY:
        return []  # B1: only history-supported salary is projected as income
    amount = projected_amount(series, request_date)
    if amount is None:
        return []
    end = request_date + timedelta(days=horizon_days - 1)
    start = request_date + timedelta(days=1) if series.is_credit else request_date
    sign = Decimal(1) if series.is_credit else Decimal(-1)
    return [
        CashItem(on, sign * series.amount_on(on, amount), series.latest_event_id, "projected", series.category,
                 series.description, series.key)
        for on in _occurrences(series, start, end)
        if not _covered(series, on, existing) and (series.ends_on is None or on < series.ends_on)
    ]


def project_all(series: list[Series], request_date: date, horizon_days: int, existing: list[CashItem]) -> list[CashItem]:
    items = [item for s in series for item in project(s, request_date, horizon_days, existing)]
    return sorted(items, key=lambda i: (i.on, -i.amount, i.event_id))
