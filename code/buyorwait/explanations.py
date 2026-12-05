"""Template explanations (DECISIONS.md: code writes the explanation) and a consistency check
that every amount and date in an explanation appears in the output fields."""
import re
from datetime import date, datetime
from decimal import Decimal

from buyorwait.money import format_amount, format_display
from buyorwait.plans import Decision
from buyorwait.schemas import OutputRow, Profile, Request


def display_date(d: date) -> str:
    return f"{d.day} {d.strftime('%B %Y')}"


def _money(ccy: str, amount: Decimal) -> str:
    return f"{ccy} {format_display(amount)}"


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:]


def _changes_clause(decision: Decision) -> str:
    parts = []
    for change in decision.plan.changes:
        subject = f"the {change.series.description.lower()}"
        if change.action == "stop":
            parts.append(f"stop {subject}")
        else:
            # the action keeps the event's own currency (same amount as spending_changes_needed)
            parts.append(f"reduce {subject} to {_money(change.series.events[-1].currency, change.new_amount)}")
    joined = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
    return joined[:1].upper() + joined[1:]


def _plan_sentence(decision: Decision, request: Request, ccy: str, minimum: str) -> str:
    plan = decision.plan
    method = decision.recommended_payment_method
    if method == "full_payment":
        tail = "" if plan.changes else " over the next 90 days"
        return f"Pay {_money(ccy, request.requested_amount)} today. This leaves at least {minimum} available{tail}."
    if method == "installments":
        first_day, each = plan.payments[0]
        return (f"Use {len(plan.payments)} installments of {_money(ccy, each)}, starting {display_date(first_day)}. "
                f"This leaves at least {minimum} available.")
    if method == "partial_payment":
        (_, first), (second_day, second) = plan.payments
        return (f"Pay {_money(ccy, first)} today and the remaining {_money(ccy, second)} on "
                f"{display_date(second_day)}. This completes the full request and keeps the {minimum} "
                f"minimum protected.")
    day, amount = plan.payments[0]
    return (f"Wait until {display_date(day)}, then pay {_money(ccy, amount)} in full. "
            f"Paying sooner would put the {minimum} minimum at risk.")


def explain(decision: Decision, request: Request, profile: Profile) -> str:
    ccy = profile.home_currency
    minimum = _money(ccy, profile.minimum_balance_to_keep)
    if decision.plan is None:
        return _not_recommended_text(decision, request, ccy, minimum)
    sentence = _plan_sentence(decision, request, ccy, minimum)
    if decision.plan.changes:
        return f"{_changes_clause(decision)}, then {_lower_first(sentence)}"
    return sentence


def _not_recommended_text(decision: Decision, request: Request, ccy: str, minimum: str) -> str:
    """Names the reason: no safe date at all, a safe date after the deadline, or a safe date that only a
    method the user will not consider (full payment) could use."""
    deadline = request.desired_completion_date
    opening = f"Do not make this payment by {display_date(deadline)}."
    earliest = decision.earliest_date_for_full_payment
    full = _money(ccy, request.requested_amount)
    if earliest is None:
        return f"{opening} None of the available options keeps the {minimum} minimum protected."
    if earliest > deadline:
        return (f"{opening} Paying {full} in full only becomes safe on {display_date(earliest)}, after this "
                f"deadline, and none of the available options keeps the {minimum} minimum protected.")
    return (f"{opening} Paying {full} in full would be safe from {display_date(earliest)}, but full payment "
            f"is not among the methods you will consider, and none of the options you accept keeps the "
            f"{minimum} minimum protected.")


def explain_unconfirmed(description: str, due: date | None) -> str:
    due_phrase = f" due {display_date(due)}" if due else ""
    return (f"Not recommended: the amount of the {description.lower()}{due_phrase} could not be confirmed "
            f"from the supplied evidence, so the payment's safety cannot be verified.")


def row_from_decision(request: Request, decision: Decision, explanation: str) -> OutputRow:
    earliest = decision.earliest_date_for_full_payment
    return OutputRow(
        request_id=request.request_id,
        amount_safe_to_pay=format_amount(decision.amount_safe_to_pay),
        affordability_status=decision.affordability_status,
        recommended_payment_method=decision.recommended_payment_method,
        payment_plan=decision.payment_plan,
        earliest_date_for_full_payment=earliest.isoformat() if earliest else "",
        spending_changes_needed=decision.spending_changes_needed,
        decision_explanation=explanation,
    )


_AMOUNT_RE = re.compile(r"\b[A-Z]{3} (\d[\d,]*(?:\.\d+)?)")
_DATE_RE = re.compile(r"\b(\d{1,2} (?:January|February|March|April|May|June|July|August|September|October|"
                      r"November|December) \d{4})\b")


def _row_amounts(row: OutputRow) -> set[Decimal]:
    amounts = {Decimal(row.amount_safe_to_pay)} if row.amount_safe_to_pay else set()
    if row.payment_plan != "none":
        amounts |= {Decimal(part.split(":")[1]) for part in row.payment_plan.split("|")}
    if row.spending_changes_needed != "none":
        amounts |= {Decimal(p.split(":")[2]) for p in row.spending_changes_needed.split("|") if p.startswith("reduce_to")}
    return amounts


def _row_dates(row: OutputRow) -> set[date]:
    dates = {date.fromisoformat(row.earliest_date_for_full_payment)} if row.earliest_date_for_full_payment else set()
    if row.payment_plan != "none":
        dates |= {date.fromisoformat(part.split(":")[0]) for part in row.payment_plan.split("|")}
    return dates


def explanation_matches_fields(text: str, row: OutputRow, context: dict | None = None) -> list[str]:
    """Mismatches between the explanation and the row. `context` adds facts that are not output
    columns but may be cited: {"amounts": {minimum, requested}, "dates": {deadline, due dates}}."""
    context = context or {}
    amounts = _row_amounts(row) | set(context.get("amounts", set()))
    dates = _row_dates(row) | set(context.get("dates", set()))
    problems = []
    for raw in _AMOUNT_RE.findall(text):
        value = Decimal(raw.replace(",", ""))
        if value not in amounts:
            problems.append(f"amount {format_amount(value)} not in output fields")
    for raw in _DATE_RE.findall(text):
        value = datetime.strptime(raw, "%d %B %Y").date()
        if value not in dates:
            problems.append(f"date {value.isoformat()} not in output fields")
    if not text.strip():
        problems.append("empty explanation")
    return problems
