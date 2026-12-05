"""Candidate plans, eligibility, spending changes, ranking and status mapping
(spec: Choosing Between Safe Plans, Allowed values; DECISIONS.md OD-1)."""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from itertools import combinations
from typing import Literal

from buyorwait import config
from buyorwait.forecast import Forecast, Payment, SpendingChange, earliest_full_payment_date, is_safe, max_safe_payment_today
from buyorwait.money import format_amount
from buyorwait.recurrence import Series
from buyorwait.schemas import PaymentOption, Profile, Request

Method = Literal["full_payment", "partial_payment", "installments", "wait"]
STOP_FLEX = {"stoppable", "reducible_or_stoppable"}
REDUCE_FLEX = {"reducible", "reducible_or_stoppable"}
# Converts an installment schedule's length to months for max_installment_months. A calendar
# month has at most 31 days, so one payment per month counts as exactly its number of payments
# (owner decision; long 28-day schedules count slightly short, see README known limitations).
DAYS_PER_MONTH = 31


@dataclass
class Plan:
    method: Method
    payments: list[Payment]
    changes: list[SpendingChange] = field(default_factory=list)
    option_id: str | None = None

    @property
    def total(self) -> Decimal:
        return sum((amount for _, amount in self.payments), Decimal(0))

    @property
    def last_date(self) -> date:
        return self.payments[-1][0]

    def rank_key(self, deadline: date) -> tuple:
        """Spec ranking: by deadline, no changes, lowest total, earliest start, fewest payments, lowest id."""
        return (self.last_date > deadline, bool(self.changes), self.total, self.payments[0][0],
                len(self.payments), self.option_id or "")


@dataclass
class Decision:
    amount_safe_to_pay: Decimal
    affordability_status: str
    recommended_payment_method: str
    earliest_date_for_full_payment: date | None
    plan: Plan | None

    @property
    def payment_plan(self) -> str:
        if self.plan is None:
            return "none"
        return "|".join(f"{d.isoformat()}:{format_amount(a)}" for d, a in self.plan.payments)

    @property
    def spending_changes_needed(self) -> str:
        if self.plan is None or not self.plan.changes:
            return "none"
        parts = []
        for change in self.plan.changes:
            if change.action == "stop":
                parts.append(f"stop:{change.series.latest_event_id}")
            else:
                parts.append(f"reduce_to:{change.series.latest_event_id}:{format_amount(change.new_amount)}")
        return "|".join(parts)


def installment_months(option: PaymentOption) -> Decimal:
    return Decimal(option.number_of_payments * (option.payment_frequency_days or 0)) / DAYS_PER_MONTH


def installment_payments(option: PaymentOption) -> list[Payment]:
    step = option.payment_frequency_days or 0
    return [(option.first_payment_date + timedelta(days=step * k), option.payment_amount)
            for k in range(option.number_of_payments)]


def eligible_installment_options(options: list[PaymentOption], profile: Profile) -> list[PaymentOption]:
    """Installments need the user's consent and a schedule within max_installment_months
    (blank means the user will not consider installments, AGENTS.md 6.1)."""
    if "installments" not in profile.payment_methods_user_will_consider or profile.max_installment_months is None:
        return []
    return [
        o for o in options
        if o.payment_method == "installments" and o.payment_frequency_days
        and installment_months(o) <= profile.max_installment_months
    ]


def change_candidates(series: list[Series], profile: Profile) -> list[SpendingChange]:
    """Only recurring debits marked flexible, in a category that is not protected and that the
    user is willing to stop or reduce. reduce_to uses the event's minimum_allowed_amount (OD-1)."""
    out: list[SpendingChange] = []
    for s in series:
        if s.is_credit or s.category in profile.expense_categories_to_protect:
            continue
        if s.flexibility in STOP_FLEX and s.category in profile.expense_categories_user_is_willing_to_stop:
            out.append(SpendingChange("stop", s, None))
        if (s.flexibility in REDUCE_FLEX and s.category in profile.expense_categories_user_is_willing_to_reduce
                and s.minimum_allowed_home is not None):  # no rate for a foreign minimum: no reduce_to
            out.append(SpendingChange("reduce_to", s, s.minimum_allowed_amount, s.minimum_allowed_home))
    return out


def _reduction(change: SpendingChange, fc: Forecast) -> Decimal:
    """Total forecast spending the change removes inside the window (OD-1 disruption measure)."""
    total = Decimal(0)
    for item in fc.items:
        if change.applies_to(item) and item.on <= fc.horizon_end:
            if change.action == "stop":
                total += -item.amount
            else:
                total += max(Decimal(0), -item.amount - (change.new_amount_home or Decimal(0)))
    return total


def _change_sets(candidates: list[SpendingChange], fc: Forecast) -> list[list[SpendingChange]]:
    """All sets of 1..3 changes on different events, ordered fewest changes, then least total
    reduction, then lowest event ids (OD-1)."""
    useful = [c for c in candidates if _reduction(c, fc) > 0]
    sets = []
    for size in range(1, config.MAX_SPENDING_CHANGES + 1):
        for combo in combinations(useful, size):
            ids = [c.series.latest_event_id for c in combo]
            if len(set(ids)) < size:
                continue  # stop and reduce on the same event are mutually exclusive
            sets.append((size, sum(_reduction(c, fc) for c in combo), sorted(ids), list(combo)))
    sets.sort(key=lambda t: (t[0], t[1], t[2]))
    return [combo for *_, combo in sets]


def _with_changes(plan: Plan, fc: Forecast, change_sets: list[list[SpendingChange]]) -> Plan | None:
    for changes in change_sets:
        if is_safe(fc, plan.payments, changes):
            return Plan(plan.method, plan.payments, changes, plan.option_id)
    return None


def _status(plan: Plan) -> str:
    if plan.method == "wait":
        return "affordable_later"
    if plan.method == "full_payment" and not plan.changes:
        return "affordable_now"
    return "affordable_with_plan"


def decide(request: Request, profile: Profile, fc: Forecast, series: list[Series],
           options: list[PaymentOption]) -> Decision:
    amount = request.requested_amount
    today = request.request_date
    deadline = request.desired_completion_date
    accepts = set(profile.payment_methods_user_will_consider)
    safe_today = min(max_safe_payment_today(fc), amount)
    earliest = earliest_full_payment_date(fc, amount)

    candidates: list[Plan] = []
    if "full_payment" in accepts:
        candidates.append(Plan("full_payment", [(today, amount)]))
        if earliest is not None and today < earliest <= deadline:
            candidates.append(Plan("wait", [(earliest, amount)]))
    if ("partial_payment" in accepts and request.allows_partial_payment and Decimal(0) < safe_today < amount
            and earliest is not None and earliest <= deadline):
        candidates.append(Plan("partial_payment", [(today, safe_today), (earliest, amount - safe_today)]))
    for option in eligible_installment_options(options, profile):
        candidates.append(Plan("installments", installment_payments(option), option_id=option.payment_option_id))

    # spec: a safe plan completes the request by the deadline and never breaks the minimum
    on_time = [p for p in candidates if p.last_date <= deadline and p.payments[0][0] >= today]
    safe = [p for p in on_time if is_safe(fc, p.payments)]
    if not safe:
        change_sets = _change_sets(change_candidates(series, profile), fc)
        if change_sets:
            changeable = [p for p in on_time if p.method in ("full_payment", "installments")]
            safe = [p for p in (_with_changes(p, fc, change_sets) for p in changeable) if p]

    if not safe:
        return Decision(safe_today, "not_affordable", "not_recommended", earliest, None)
    best = min(safe, key=lambda p: p.rank_key(deadline))
    return Decision(safe_today, _status(best), best.method, earliest, best)
