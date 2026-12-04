"""Small builders for synthetic test data (no dataset rows)."""
from datetime import date, timedelta
from decimal import Decimal

from buyorwait.schemas import Event, PaymentOption, Profile, Request

_counter = [0]


def event(
    on: date,
    amount: str | None,
    *,
    direction: str = "debit",
    status: str = "settled",
    category: str = "rent",
    description: str | None = None,
    event_type: str | None = None,
    currency: str = "ZAR",
    settlement: date | None = None,
    linked: str | None = None,
    flexibility: str = "fixed",
    minimum_allowed: str | None = None,
    event_id: str | None = None,
    user_id: str = "user_t",
) -> Event:
    _counter[0] += 1
    return Event(
        event_id=event_id or f"ev_{_counter[0]:05d}",
        user_id=user_id,
        event_type=event_type or ("income" if direction == "credit" else "expense"),
        description=description or f"{category} payment",
        category=category,
        direction=direction,
        amount=None if amount is None else Decimal(amount),
        currency=currency,
        event_date=on,
        settlement_date=settlement or on,
        status=status,
        linked_event_id=linked,
        flexibility=flexibility,
        minimum_allowed_amount=None if minimum_allowed is None else Decimal(minimum_allowed),
    )


def monthly(day: int, months: list[tuple[int, int]], amount: str, **kwargs) -> list[Event]:
    return [event(date(y, m, day), amount, **kwargs) for y, m in months]


def b0_events() -> list[Event]:
    """Baseline B0 from docs/edge-case-plan.md."""
    rent = monthly(1, [(2025, 12), (2026, 1), (2026, 2), (2026, 3)], "5000", category="rent",
                   description="Apartment rent")
    salary = monthly(25, [(2025, 12), (2026, 1), (2026, 2)], "12000", direction="credit",
                     category="salary", description="Salary deposit")
    return rent + salary


def b0_profile(**overrides) -> Profile:
    values = dict(
        user_id="user_t", home_currency="ZAR", current_available_balance=Decimal("30000"),
        minimum_balance_to_keep=Decimal("10000"), expense_categories_to_protect=["rent"],
        payment_methods_user_will_consider=["full_payment"], max_installment_months=None,
    )
    values.update(overrides)
    return Profile(**values)


def b0_request(**overrides) -> Request:
    values = dict(
        request_id="request_t", user_id="user_t", request_date=date(2026, 3, 10),
        request_type="purchase", requested_amount=Decimal("25000"),
        desired_completion_date=date(2026, 4, 10), allows_partial_payment=False,
    )
    values.update(overrides)
    return Request(**values)


def full_option(request: Request, option_id: str = "opt_1") -> PaymentOption:
    return PaymentOption(
        payment_option_id=option_id, request_id=request.request_id, payment_method="full_payment",
        payment_amount=request.requested_amount, number_of_payments=1,
        first_payment_date=request.request_date, total_payable_amount=request.requested_amount,
    )


def installment_option(request: Request, option_id: str, amount: str, n: int, first: date,
                       every: int = 30) -> PaymentOption:
    total = Decimal(amount) * n
    return PaymentOption(
        payment_option_id=option_id, request_id=request.request_id, payment_method="installments",
        payment_amount=Decimal(amount), number_of_payments=n, first_payment_date=first,
        payment_frequency_days=every, financing_fee=total - request.requested_amount,
        total_payable_amount=total,
    )


def days(start: date, n: int) -> date:
    return start + timedelta(days=n)
