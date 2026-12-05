"""Deterministic application of extracted evidence to the cash forecast (spec: messages and images
clarify, amend, cancel, delay or confirm; AGENTS.md 6.3 conflict order).

Facts are applied oldest first, so a newer record from the same source overrides an older one;
an explicit cancellation removes its target for good. A fact that would make the forecast less
conservative (adds or raises a credit, removes or lowers a debit, moves income earlier) is applied
only when it is high-confidence and neither an unverified claim nor a request for money from the
user; otherwise it is skipped and a review note is written. Images fill blank amounts."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from buyorwait import config
from buyorwait.cash_state import CashItem, UnknownAmount
from buyorwait.money import convert, round_cents
from buyorwait.recurrence import SALARY_CATEGORY, Series, add_months, project_all, projected_amount, unpriced_all
from buyorwait.schemas import Event, EvidenceFact, ExchangeRate, ImageFact, ImageRef, Message, Request

Fact = tuple[Message | ImageRef, EvidenceFact | ImageFact]
Record = tuple[str, date]  # (currency, settlement date) of an event row a fact changes
INCOME_TYPES = {"income_ended", "new_income_confirmed"}
DATE_MOVE_WINDOW_DAYS = 31  # a payday move applies to the next credit of that category within a month


class _Context:
    def __init__(self, request: Request, home_ccy: str, rates: list[ExchangeRate], events: dict[str, Event]):
        self.request = request
        self.home_ccy = home_ccy
        self.rates = rates
        self.events = events
        self.horizon_end = request.request_date + timedelta(days=config.FORECAST_DAYS - 1)
        self.notes: list[str] = []

    def note(self, text: str) -> None:
        """A review note, written once even when one fact touches several series."""
        if text not in self.notes:
            self.notes.append(text)

    def home(self, amount: Decimal, currency: str, on: date, source: str) -> Decimal | None:
        """Image amounts: callers pass the image's currency or, when it gives none, the linked event's."""
        value = convert(amount, currency, self.home_ccy, on, self.rates)
        if value is None:
            self.note(f"{source}: no exchange rate for {currency} on {on}; evidence not applied")
        return value

    def record(self, event_id: str | None) -> list[Record]:
        event = self.events.get(event_id or "")
        return [(event.currency, event.cash_date)] if event else []

    def stated_amount(self, fact: EvidenceFact, records: list[Record], fallback_on: date, source: str,
                      credit: bool) -> Decimal | None:
        """A message amount in home currency. It is in fact.currency or, when the message gives none,
        in the currency of each record it changes, converted at that record's settlement date (the
        rate the record itself was converted at, AGENTS.md 6.1). With no record it is read in the
        home currency on fallback_on. When several records give different readings, the safer one
        is used: the lowest for income, the highest for a debit (AGENTS.md 6.3). If any reading has
        no rate, the fact is not applied."""
        readings = []
        for currency, on in records or [(self.home_ccy, fallback_on)]:
            currency = fact.currency or currency
            value = convert(fact.new_amount, currency, self.home_ccy, on, self.rates)
            if value is None:
                self.note(f"{source}: no exchange rate for {currency} on {on}; evidence not applied")
                return None
            readings.append(value)
        return min(readings) if credit else max(readings)

    def permitted(self, fact: EvidenceFact, source: str, more_money: bool) -> bool:
        """Conservative changes always apply; money-adding changes need a verified, high-confidence fact."""
        if not more_money:
            return True
        if fact.is_unverified_claim or fact.requests_payment_from_user or fact.confidence != "high":
            self.note(f"{source}: {fact.change_type} would add money but is unverified, asks for payment "
                      f"or is low-confidence; not applied")
            return False
        return True


def _source_id(source: Message | ImageRef) -> str:
    return source.message_id if isinstance(source, Message) else source.image_id


def _timestamp(source: Message | ImageRef) -> datetime:
    return source.sent_at if isinstance(source, Message) else datetime.min.replace(tzinfo=timezone.utc)


def _known_by(source: Message | ImageRef, request: Request) -> bool:
    """A message sent after request_date was not available when the request was evaluated."""
    return not isinstance(source, Message) or source.sent_at.date() <= request.request_date


def _target_series(fact: EvidenceFact, series: list[Series]) -> list[Series]:
    if fact.event_id:
        linked = [s for s in series if any(e.event_id == fact.event_id for e in s.events)]
        if linked:
            return linked
    if not fact.subject_category:
        return []
    wanted = fact.subject_category.casefold()
    found = [s for s in series if s.category.casefold() == wanted]
    return [s for s in found if s.is_credit] if fact.change_type in INCOME_TYPES else found


def _image_amount(fact: ImageFact, on: date) -> Decimal | None:
    """Outstanding balance when printed; the late amount when the cash date is after the due date
    (safer interpretation); otherwise the printed total."""
    if not fact.legible:
        return None
    if fact.due_date and fact.amount_after_due_date is not None and on > fact.due_date:
        return fact.amount_after_due_date
    return fact.balance_due if fact.balance_due is not None else fact.total_amount


def _apply_images(facts: list[tuple[ImageRef, ImageFact]], unknowns: list[UnknownAmount], series: list[Series],
                  items: list[CashItem], ctx: _Context) -> list[UnknownAmount]:
    remaining = list(unknowns)
    for image, fact in facts:
        target = image.related_event_id
        unknown = next((u for u in remaining if u.event_id == target), None)
        if unknown is not None:
            raw = _image_amount(fact, unknown.on)
            value = None if raw is None else ctx.home(raw, fact.currency or unknown.currency,
                                                      unknown.conversion_date, image.image_id)
            if value is None:
                continue
            sign = Decimal(1) if unknown.direction == "credit" else Decimal(-1)
            items.append(CashItem(unknown.on, sign * value, unknown.event_id, "evidence", unknown.category,
                                 unknown.description))
            remaining.remove(unknown)
            continue
        for s in series:
            event = next((e for e in s.events if e.event_id == target and e.event_id not in s.home_amounts), None)
            raw = None if event is None or not fact.legible else fact.total_amount
            value = None if raw is None else ctx.home(raw, fact.currency or event.currency, event.cash_date,
                                                      image.image_id)
            if value is not None:
                s.home_amounts[event.event_id] = value
    return remaining


def _series_record(fact: EvidenceFact, series: Series) -> Record:
    """The event the fact names when it is in the series, else the series' latest event."""
    event = next((e for e in series.events if e.event_id == fact.event_id), series.events[-1])
    return event.currency, event.cash_date


def _amended_amount(fact: EvidenceFact, base: Decimal | None, records: list[Record], since: date, source: str,
                    ctx: _Context, credit: bool) -> Decimal | None:
    if fact.new_amount is not None:
        return ctx.stated_amount(fact, records, since, source, credit)
    if fact.percent_change is not None and base is not None:
        return round_cents(base * (1 + fact.percent_change / 100))
    return None


def _apply_category_total(source: str, fact: EvidenceFact, incomes: list[Series], ctx: _Context) -> None:
    """A stated amount for an income category paid by several series (e.g. "one employment record has
    ended; the remaining monthly salary is X") is the category total: it is projected on the latest
    pay day only and the other series stop (safer interpretation)."""
    since = fact.effective_date or ctx.request.request_date
    bases = [projected_amount(s, ctx.request.request_date) for s in incomes]
    if any(b is None for b in bases):
        return
    total = sum(bases, Decimal(0))
    new = _amended_amount(fact, total, [_series_record(fact, s) for s in incomes], since, source, ctx, credit=True)
    if new is None or not ctx.permitted(fact, source, more_money=new > total):
        return
    keep = max(incomes, key=lambda s: (max(a.day for a in s.anchors), s.key))
    keep.amount_changes.append((since, new))
    for other in incomes:
        if other is not keep:
            other.ends_on = min(since, other.ends_on or since)


def _apply_to_series(source: str, fact: EvidenceFact, series: list[Series], ctx: _Context) -> None:
    """Amendments and endings of recurring items, before projection."""
    targets = _target_series(fact, series)
    incomes = [s for s in targets if s.is_credit]
    if fact.change_type in ("amount_change", "new_income_confirmed") and not fact.event_id and len(incomes) > 1:
        _apply_category_total(source, fact, incomes, ctx)
        targets = [s for s in targets if not s.is_credit]
    # A currency-less amount matched by category to several series is one statement: it gets one
    # (safest) reading across their currencies, not a different reading per series.
    shared = [_series_record(fact, s) for s in targets] if not fact.currency and not fact.event_id else None
    named = ctx.record(fact.event_id)  # a named event outside the series (e.g. a one-off row)
    for s in targets:
        since = fact.effective_date or ctx.request.request_date
        if fact.change_type in ("income_ended", "cancellation"):
            if ctx.permitted(fact, source, more_money=not s.is_credit):
                s.ends_on = min(since, s.ends_on or since)
            continue
        base = projected_amount(s, ctx.request.request_date)
        in_series = any(e.event_id == fact.event_id for e in s.events)
        if in_series:
            records = [_series_record(fact, s)]
        elif named:  # weigh the named row's currency against the series' own (safer reading)
            records = named + [_series_record(fact, s)]
        else:
            records = shared or [_series_record(fact, s)]
        new = _amended_amount(fact, base, records, since, source, ctx, s.is_credit)
        if new is None or base is None or new == base:
            continue
        if ctx.permitted(fact, source, more_money=(new > base) == s.is_credit):
            s.amount_changes.append((since, new))


def _is_series_fact(fact: EvidenceFact, items: list[CashItem]) -> bool:
    if fact.event_id and any(i.event_id == fact.event_id and i.kind != "projected" for i in items):
        return False
    if fact.change_type == "new_income_confirmed":
        return fact.effective_date is None
    return fact.change_type in ("amount_change", "income_ended", "cancellation")


def _apply_to_item(source: str, fact: EvidenceFact, items: list[CashItem], ctx: _Context) -> list[CashItem]:
    """Changes to one known cash movement, after projection."""
    matches = [i for i in items if fact.event_id and i.event_id == fact.event_id and i.kind != "projected"]
    for item in matches:
        is_credit = item.amount > 0
        if fact.change_type in ("cancellation", "not_yet_received"):
            if ctx.permitted(fact, source, more_money=not is_credit):
                items = [i for i in items if i is not item]
        elif fact.change_type == "amount_change" and fact.new_amount is not None:
            new = ctx.stated_amount(fact, ctx.record(item.event_id), item.on, source, is_credit)
            if new is not None and ctx.permitted(fact, source, more_money=(new > abs(item.amount)) == is_credit):
                items = [replace(i, amount=new if is_credit else -new) if i is item else i for i in items]
        elif fact.change_type == "date_change" and fact.effective_date:
            if ctx.permitted(fact, source, more_money=(fact.effective_date < item.on) == is_credit):
                items = [replace(i, on=fact.effective_date) if i is item else i for i in items]
    if matches:
        return items
    if fact.change_type == "date_change" and fact.effective_date and fact.subject_category:
        return _move_next_credit(source, fact, items, ctx)
    if fact.change_type == "new_income_confirmed" and fact.new_amount is not None and fact.effective_date:
        return _add_confirmed_income(source, fact, items, ctx)
    if fact.change_type == "new_recurring_expense" and fact.new_amount is not None:
        return items + _new_expense_items(source, fact, ctx)
    return items


def _move_next_credit(source: str, fact: EvidenceFact, items: list[CashItem], ctx: _Context) -> list[CashItem]:
    wanted = fact.subject_category.casefold()
    near = [i for i in items if i.amount > 0 and i.category.casefold() == wanted
            and abs((i.on - fact.effective_date).days) <= DATE_MOVE_WINDOW_DAYS]
    if not near:
        return items
    target = min(near, key=lambda i: i.on)
    if not ctx.permitted(fact, source, more_money=fact.effective_date < target.on):
        return items
    return [replace(i, on=fact.effective_date) if i is target else i for i in items]


def _add_confirmed_income(source: str, fact: EvidenceFact, items: list[CashItem], ctx: _Context) -> list[CashItem]:
    """Only salary counts as confirmed income (spec: count confirmed salary on its settlement date).
    Any other confirmed or approved payment, e.g. a client invoice awaiting settlement, is a credit
    that has not settled yet and is not counted, whatever confidence the model gave it."""
    if (fact.subject_category or "").casefold() != SALARY_CATEGORY:
        ctx.note(f"{source}: {fact.change_type} is not salary; not counted until it settles")
        return items
    on = fact.effective_date
    if not ctx.request.request_date <= on <= ctx.horizon_end or not ctx.permitted(fact, source, more_money=True):
        return items
    category = (fact.subject_category or "income").casefold()
    tolerance = max(config.FIXED_GAP_TOLERANCE_DAYS, config.MONTHLY_TOLERANCE_DAYS)
    same = [i for i in items if i.amount > 0 and i.category.casefold() == category and abs((i.on - on).days) <= tolerance]
    # The currency of the income it confirms (a projected item carries its series' latest event id).
    records = ctx.record(same[0].event_id) if same else ctx.record(fact.event_id)
    amount = ctx.stated_amount(fact, records, on, source, credit=True)
    if amount is None:
        return items
    if same:  # the confirmed credit is already in the forecast: confirm its date and amount
        return [replace(i, on=on, amount=amount) if i is same[0] else i for i in items]
    return items + [CashItem(on, amount, f"evidence:{source}", "evidence", category, "Confirmed income")]


def _new_expense_items(source: str, fact: EvidenceFact, ctx: _Context) -> list[CashItem]:
    """A new recurring expense is projected monthly from its start date (safer interpretation)."""
    start = max(fact.effective_date or ctx.request.request_date, ctx.request.request_date)
    amount = ctx.stated_amount(fact, [], start, source, credit=False)  # no linked record: home currency
    if amount is None:
        return []
    out, k = [], 0
    while (on := add_months(start, k)) <= ctx.horizon_end:
        out.append(CashItem(on, -amount, f"evidence:{source}", "evidence", fact.subject_category or "other",
                            "New recurring expense"))
        k += 1
    return out


def _normalized(fact: EvidenceFact) -> EvidenceFact:
    """"Income ended; the remaining salary is X" is read by the model either as income_ended or as an
    amount_change. With a stated remaining amount it is always handled as an amount change (the
    category total), so the same message gets the same treatment whichever label the model picks."""
    if fact.change_type == "income_ended" and fact.new_amount is not None:
        return fact.model_copy(update={"change_type": "amount_change"})
    return fact


def apply_evidence(items: list[CashItem], series: list[Series], unknowns: list[UnknownAmount], facts: list[Fact],
                   request: Request, home_ccy: str, rates: list[ExchangeRate], events: dict[str, Event]
                   ) -> tuple[list[CashItem], list[Series], list[UnknownAmount], list[str]]:
    """Returns the full item list (including projections), the amended series, the amounts that are
    still unknown, and review notes. `events` (event_id -> row) gives the currency and settlement
    date of the records that message amounts change."""
    ctx = _Context(request, home_ccy, rates, events)
    known = sorted((f for f in facts if _known_by(f[0], request)), key=lambda f: (_timestamp(f[0]), _source_id(f[0])))
    images = [(s, f) for s, f in known if isinstance(f, ImageFact)]
    messages = [(s, _normalized(f)) for s, f in known if isinstance(f, EvidenceFact)]
    items = list(items)
    remaining = _apply_images(images, unknowns, series, items, ctx)
    for source, fact in messages:
        if _is_series_fact(fact, items):
            _apply_to_series(_source_id(source), fact, series, ctx)
    remaining = remaining + unpriced_all(series, request.request_date, config.FORECAST_DAYS, items)
    items = items + project_all(series, request.request_date, config.FORECAST_DAYS, items)
    for source, fact in messages:
        if not _is_series_fact(fact, items):
            items = _apply_to_item(_source_id(source), fact, items, ctx)
    return sorted(items, key=lambda i: (i.on, -i.amount, i.event_id)), series, remaining, ctx.notes
