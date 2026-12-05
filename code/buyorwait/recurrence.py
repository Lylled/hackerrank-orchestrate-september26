"""Recurrence detection and 90-day projection (DECISIONS.md: forecasting A1, B1, C1; OD-2).

Series are found in two passes over settled history plus scheduled rows, using each row's
event_date (the due date; a late settlement does not change the schedule):
1. per (category, direction): spending in one category often has varying merchant names,
   so a weekly grocery habit only shows as regular at category level;
2. per (category, description, direction) for groups whose category as a whole is not
   regular (e.g. a payroll series next to a one-off arrears payment), or whose category-level
   fixed gap only comes from several bills that are each regular on their own.
"""
from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from statistics import median, median_high
from typing import Literal

from buyorwait import config
from buyorwait.cash_state import CashItem, UnknownAmount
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
    minimum_allowed_amount: Decimal | None  # in the latest event's currency (used in the output action)
    minimum_allowed_home: Decimal | None = None  # the same in home currency (used in the forecast)
    home_amounts: dict[str, Decimal] = field(default_factory=dict)  # event_id -> amount in home currency
    unconverted_event_ids: list[str] = field(default_factory=list)  # rows with an amount but no usable rate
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


def _consecutive_months(cluster: list[Event], shifted: set[str]) -> bool:
    """Once per consecutive month; a shifted event (paid just before a month end) counts toward
    the following month."""
    months = [_month_index(e.event_date) + (e.event_id in shifted) for e in cluster]
    return all(b - a == 1 for a, b in zip(months, months[1:]))


def _merge_across_month_end(clusters: list[list[Event]]) -> tuple[list[list[Event]], set[str]]:
    """A bill due near a month boundary can fall on the 1st one month and the 30th or 31st another.
    The first (early-day) and last (late-day) clusters are merged when they are within the monthly
    tolerance across the month end, their date ranges overlap, and the merged cluster still has one
    occurrence per consecutive month; otherwise they stay separate (e.g. two genuine pay days on the
    1st and the 30th, or one bill ending as another starts). Returns the clusters and the ids of the
    events that count toward the following month."""
    if len(clusters) < 2:
        return clusters, set()
    first, last = clusters[0], clusters[-1]
    distance = min(e.event_date.day for e in first) + 31 - max(e.event_date.day for e in last)
    overlap = (min(e.event_date for e in last) <= max(e.event_date for e in first)
               and min(e.event_date for e in first) <= max(e.event_date for e in last))
    if distance > config.MONTHLY_TOLERANCE_DAYS or not overlap:
        return clusters, set()
    merged = sorted(first + last, key=lambda x: (x.event_date, x.event_id))
    shifted = {e.event_id for e in last}
    if not _consecutive_months(merged, shifted):
        return clusters, set()
    return [merged, *clusters[1:-1]], shifted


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
    clusters, shifted = _merge_across_month_end(clusters)
    for cluster in clusters:
        if len(cluster) < min_count or not _consecutive_months(cluster, shifted):
            return None
    return clusters


def _is_active(last: date, cadence: Cadence, request_date: date) -> bool:
    return (request_date - last).days <= _cadence_days(cadence) * config.ACTIVE_WITHIN_CADENCES


def _make_series(key: tuple[str, str, str], events: list[Event], cadence: Cadence) -> Series:
    latest = events[-1]
    return Series(key, events, cadence, [latest.event_date], latest.event_id, latest.flexibility,
                  latest.minimum_allowed_amount)


def _regular_descriptions(events: list[Event], key: tuple[str, str, str], request_date: date) -> list[Series] | None:
    """Two bills in one category about two weeks apart (e.g. one on the 5th, one on the 20th) also
    show a fixed gap at category level. When the category's events split by description into two
    or more groups that are each regular on their own, those are the real series: each keeps its
    own amount, currency and latest event (so a stop/reduce action changes only that bill).
    Returns None when the split does not hold (e.g. groceries with many irregular merchant names)."""
    category, _, direction = key
    by_description: dict[str, list[Event]] = defaultdict(list)
    for e in events:
        by_description[e.description].append(e)
    if len(by_description) < 2:
        return None
    found: list[Series] = []
    for description, group in by_description.items():
        series = _detect_group(group, (category, description, direction), request_date)
        if series is None:
            return None
        found.extend(series)
    return found


def _detect_group(events: list[Event], key: tuple[str, str, str], request_date: date) -> list[Series] | None:
    """Series for one group, or None when the group is not regular. A monthly group with several
    day-of-month clusters (e.g. two pay days) gives one series per cluster that is still active."""
    category, description, direction = key
    min_count = _min_occurrences(category, direction)
    if len(events) < min_count:
        return None
    cadence = _fixed_gap_cadence([e.event_date for e in events])
    if cadence:
        # Bills only: income keeps the merged series, so its variability check (B1) still sees every
        # payment when a payroll description changes.
        split = not description and direction == "debit"
        separate = _regular_descriptions(events, key, request_date) if split else None
        if separate is not None:
            return separate
        return [_make_series(key, events, cadence)] if _is_active(events[-1].event_date, cadence, request_date) else []
    clusters = _monthly_clusters(events, min_count)
    if clusters is None:
        return None
    if len(clusters) == 1:
        sub_keys = [key]
    else:
        sub_keys = [(category, f"{description}@day{min(e.event_date.day for e in c)}", direction)
                    for c in clusters]
    return [_make_series(k, c, "monthly") for k, c in zip(sub_keys, clusters)
            if _is_active(c[-1].event_date, "monthly", request_date)]


def _home_amounts(events: list[Event], home_ccy: str | None, rates: list[ExchangeRate]
                  ) -> tuple[dict[str, Decimal], set[str]]:
    """Amounts in the home currency at each row's own settlement-date rate, and the ids of rows that
    have an amount but no usable rate. Neither kind of missing amount is ever treated as zero."""
    out, unconverted = {}, set()
    for e in events:
        if e.amount is None:
            continue
        value = e.amount if home_ccy is None else convert(e.amount, e.currency, home_ccy, e.cash_date, rates)
        if value is None:
            unconverted.add(e.event_id)
        else:
            out[e.event_id] = value
    return out, unconverted


def _minimum_in_home(series: Series, home_ccy: str | None, rates: list[ExchangeRate]) -> Decimal | None:
    """minimum_allowed_amount at the latest event's settlement-date rate; None when there is no rate."""
    if series.minimum_allowed_amount is None or home_ccy is None:
        return series.minimum_allowed_amount
    latest = series.events[-1]
    return convert(series.minimum_allowed_amount, latest.currency, home_ccy, latest.cash_date, rates)


def detect_series(events: list[Event], request_date: date, home_ccy: str | None = None,
                  rates: list[ExchangeRate] | None = None) -> list[Series]:
    """home_ccy None means amounts are already in the home currency (no conversion)."""
    history = _history(events, request_date)
    amounts, unconverted = _home_amounts(history, home_ccy, rates or [])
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
        s.unconverted_event_ids = [e.event_id for e in s.events if e.event_id in unconverted]
        s.minimum_allowed_home = _minimum_in_home(s, home_ccy, rates or [])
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


def _projection_dates(series: Series, request_date: date, horizon_days: int, existing: list[CashItem]) -> list[date]:
    """Occurrences over [request_date, request_date + horizon_days - 1] that are not already in the
    forecast and fall before any end date. Debits may fall on request_date itself; credits only
    after it (financially safer interpretation). Only history-supported salary is projected as
    income (B1)."""
    if series.is_credit and series.category != SALARY_CATEGORY:
        return []
    end = request_date + timedelta(days=horizon_days - 1)
    start = request_date + timedelta(days=1) if series.is_credit else request_date
    return [on for on in _occurrences(series, start, end)
            if not _covered(series, on, existing) and (series.ends_on is None or on < series.ends_on)]


def is_unpriced(series: Series, request_date: date) -> bool:
    """No recent amount could be converted to the home currency, although recent rows have one."""
    start = request_date - timedelta(days=config.RECENT_WINDOW_DAYS)
    unconverted = set(series.unconverted_event_ids) - set(series.home_amounts)
    return not _recent_amounts(series, request_date) and any(
        e.event_id in unconverted and e.event_date > start for e in series.events)


def project(series: Series, request_date: date, horizon_days: int, existing: list[CashItem]) -> list[CashItem]:
    """Projected cash items. A series without a projected amount yields none; if that is because no
    recent amount could be converted, `unpriced_occurrences` turns its dates into unknown amounts."""
    amount = projected_amount(series, request_date)
    if amount is None:
        return []
    sign = Decimal(1) if series.is_credit else Decimal(-1)
    return [CashItem(on, sign * series.amount_on(on, amount), series.latest_event_id, "projected", series.category,
                     series.description, series.key)
            for on in _projection_dates(series, request_date, horizon_days, existing)]


def unpriced_occurrences(series: Series, request_date: date, horizon_days: int,
                         existing: list[CashItem]) -> list[UnknownAmount]:
    """Every occurrence of an unpriced series becomes an unknown amount (never zero, never dropped),
    with the same date filters as projected items. Amendments never apply to such a series, because
    they need a base amount (evidence_application._apply_to_series)."""
    if not is_unpriced(series, request_date):
        return []
    return [UnknownAmount(series.latest_event_id, "no_exchange_rate", on, series.description,
                          series.key[2], series.category, series.events[-1].currency, projected=True)
            for on in _projection_dates(series, request_date, horizon_days, existing)]


def project_all(series: list[Series], request_date: date, horizon_days: int, existing: list[CashItem]) -> list[CashItem]:
    items = [item for s in series for item in project(s, request_date, horizon_days, existing)]
    return sorted(items, key=lambda i: (i.on, -i.amount, i.event_id))


def unpriced_all(series: list[Series], request_date: date, horizon_days: int,
                 existing: list[CashItem]) -> list[UnknownAmount]:
    unknowns = [u for s in series for u in unpriced_occurrences(s, request_date, horizon_days, existing)]
    return sorted(unknowns, key=lambda u: (u.on, u.event_id))
