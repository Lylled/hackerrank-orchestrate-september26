"""Recurrence detection and 90-day projection (DECISIONS.md: forecasting A1, B1, C1; OD-2).

Series are found in two passes over settled history:
1. per (category, direction): spending in one category often has varying merchant names,
   so a weekly grocery habit only shows as regular at category level;
2. per (category, description, direction) for groups whose category as a whole is not
   regular (e.g. a payroll series next to a one-off arrears payment).
"""
from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from buyorwait import config
from buyorwait.cash_state import CashItem
from buyorwait.schemas import Event

Cadence = Literal["weekly", "fortnightly", "monthly"]
SALARY_CATEGORY = "salary"
NOT_RECURRING_TYPES = {"refund", "investment_sale", "investment_valuation"}  # spec: refunds are not recurring


@dataclass
class Series:
    key: tuple[str, str, str]  # (category, description, direction); description "" = whole category
    events: list[Event]
    cadence: Cadence
    anchors: list[date]  # last occurrence per day-of-month cluster (one anchor for weekly/fortnightly)
    latest_event_id: str
    flexibility: str
    minimum_allowed_amount: Decimal | None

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
    return sorted(
        (
            e
            for e in events
            if e.status == "settled"
            and e.cash_date <= request_date
            and e.direction in ("debit", "credit")
            and e.event_type not in NOT_RECURRING_TYPES
        ),
        key=lambda e: (e.cash_date, e.event_id),
    )


def _min_occurrences(category: str, direction: str) -> int:
    if category == SALARY_CATEGORY and direction == "credit":
        return config.MIN_OCCURRENCES_SALARY
    return config.MIN_OCCURRENCES_EXPENSE


def _fixed_gap_cadence(dates: list[date]) -> Cadence | None:
    gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
    for cadence in ("weekly", "fortnightly"):
        step, tol = config.CADENCE_DAYS[cadence], config.GAP_TOLERANCE_DAYS[cadence]
        if gaps and all(abs(g - step) <= tol for g in gaps):
            return cadence
    return None


def _month_index(d: date) -> int:
    return d.year * 12 + d.month


def _monthly_clusters(dates: list[date], min_count: int) -> list[date] | None:
    """Split dates into day-of-month clusters; each must occur once per consecutive month.
    Returns the last date of each cluster, or None when the dates are not monthly."""
    tol = config.GAP_TOLERANCE_DAYS["monthly"]
    clusters: list[list[date]] = []
    for d in sorted(dates, key=lambda x: (x.day, x)):
        if clusters and d.day - clusters[-1][0].day <= tol:
            clusters[-1].append(d)
        else:
            clusters.append([d])
    anchors = []
    for cluster in clusters:
        cluster.sort()
        months = [_month_index(d) for d in cluster]
        if len(cluster) < min_count or any(b - a != 1 for a, b in zip(months, months[1:])):
            return None
        anchors.append(cluster[-1])
    return sorted(anchors)


def _detect_group(events: list[Event], key: tuple[str, str, str], request_date: date) -> Series | None:
    category, _, direction = key
    min_count = _min_occurrences(category, direction)
    dates = [e.cash_date for e in events]
    if len(events) < min_count:
        return None
    cadence: Cadence | None = _fixed_gap_cadence(dates)
    anchors = [dates[-1]] if cadence else None
    if cadence is None:
        anchors = _monthly_clusters(dates, min_count)
        cadence = "monthly" if anchors else None
    if cadence is None or anchors is None:
        return None
    active_days = config.CADENCE_DAYS[cadence] * config.ACTIVE_WITHIN_CADENCES
    if (request_date - dates[-1]).days > active_days:
        return None
    latest = events[-1]
    return Series(key, events, cadence, anchors, latest.event_id, latest.flexibility,
                  latest.minimum_allowed_amount)


def detect_series(events: list[Event], request_date: date) -> list[Series]:
    history = _history(events, request_date)
    by_category: dict[tuple[str, str], list[Event]] = defaultdict(list)
    for e in history:
        by_category[(e.category, e.direction)].append(e)
    found: list[Series] = []
    for (category, direction), group in by_category.items():
        whole = _detect_group(group, (category, "", direction), request_date)
        if whole:
            found.append(whole)
            continue
        by_description: dict[str, list[Event]] = defaultdict(list)
        for e in group:
            by_description[e.description].append(e)
        for description, sub in by_description.items():
            series = _detect_group(sub, (category, description, direction), request_date)
            if series:
                found.append(series)
    return sorted(found, key=lambda s: s.key)


def _recent_amounts(series: Series, request_date: date) -> list[Decimal]:
    start = request_date - timedelta(days=config.RECENT_WINDOW_DAYS)
    return [e.amount for e in series.events if e.amount is not None and e.cash_date > start]


def projected_amount(series: Series, request_date: date) -> Decimal | None:
    """B1: salary uses the lowest recent amount; C1: debits use the highest recent amount."""
    amounts = _recent_amounts(series, request_date)
    if not amounts:
        return None
    return min(amounts) if series.is_credit else max(amounts)


def _add_months(anchor: date, months: int) -> date:
    index = anchor.month - 1 + months
    year, month = anchor.year + index // 12, index % 12 + 1
    return date(year, month, min(anchor.day, monthrange(year, month)[1]))


def _occurrences(series: Series, start: date, end: date) -> list[date]:
    out: list[date] = []
    for anchor in series.anchors:
        k = 1
        while True:
            if series.cadence == "monthly":
                d = _add_months(anchor, k)
            else:
                d = anchor + timedelta(days=config.CADENCE_DAYS[series.cadence] * k)
            if d > end:
                break
            if d >= start:
                out.append(d)
            k += 1
    return sorted(out)


def _covered(series: Series, on: date, existing: list[CashItem]) -> bool:
    """A scheduled or pending row of the same category and direction near the projected date
    already represents this occurrence, so it is not counted twice."""
    tol = config.GAP_TOLERANCE_DAYS[series.cadence]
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
        CashItem(on, sign * amount, series.latest_event_id, "projected", series.category,
                 series.description, series.key)
        for on in _occurrences(series, start, end)
        if not _covered(series, on, existing)
    ]


def project_all(series: list[Series], request_date: date, horizon_days: int, existing: list[CashItem]) -> list[CashItem]:
    items = [item for s in series for item in project(s, request_date, horizon_days, existing)]
    return sorted(items, key=lambda i: (i.on, -i.amount, i.event_id))
