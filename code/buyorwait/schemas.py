"""Pydantic models for input rows and output rows."""
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, WithJsonSchema, field_validator

OUTPUT_COLUMNS = [
    "request_id",
    "amount_safe_to_pay",
    "affordability_status",
    "recommended_payment_method",
    "payment_plan",
    "earliest_date_for_full_payment",
    "spending_changes_needed",
    "decision_explanation",
]
AFFORDABILITY_STATUSES = {"affordable_now", "affordable_with_plan", "affordable_later", "not_affordable"}
PAYMENT_METHODS = {"full_payment", "partial_payment", "installments", "wait", "not_recommended"}


def _blank_to_none(value: object) -> object:
    return None if isinstance(value, str) and value.strip() == "" else value


def _split_pipe(value: object) -> object:
    if isinstance(value, str):
        return [part.strip() for part in value.split("|") if part.strip()]
    return value


class InputRow(BaseModel):
    @field_validator("*", mode="before")
    @classmethod
    def blank_strings_are_none(cls, value: object) -> object:
        return _blank_to_none(value)


class Profile(InputRow):
    user_id: str
    home_currency: str
    current_available_balance: Decimal
    minimum_balance_to_keep: Decimal
    financial_priorities: list[str] = []
    expense_categories_to_protect: list[str] = []
    expense_categories_user_is_willing_to_reduce: list[str] = []
    expense_categories_user_is_willing_to_stop: list[str] = []
    payment_methods_user_will_consider: list[str] = []
    max_installment_months: int | None = None

    @field_validator(
        "financial_priorities",
        "expense_categories_to_protect",
        "expense_categories_user_is_willing_to_reduce",
        "expense_categories_user_is_willing_to_stop",
        "payment_methods_user_will_consider",
        mode="before",
    )
    @classmethod
    def split_lists(cls, value: object) -> object:
        return [] if value is None else _split_pipe(value)


class Event(InputRow):
    event_id: str
    user_id: str
    event_type: str
    description: str
    category: str
    direction: Literal["debit", "credit", "non_cash"]
    amount: Decimal | None = None
    currency: str
    event_date: date
    settlement_date: date | None = None
    status: Literal["settled", "pending", "scheduled", "cancelled", "failed", "unrealized"]
    linked_event_id: str | None = None
    flexibility: str
    minimum_allowed_amount: Decimal | None = None

    @property
    def cash_date(self) -> date:
        """Date the money moves: settlement date when known, else the event date."""
        return self.settlement_date or self.event_date


class Request(InputRow):
    request_id: str
    user_id: str
    request_date: date
    request_type: str
    requested_amount: Decimal
    desired_completion_date: date
    allows_partial_payment: bool
    request_text: str = ""


class PaymentOption(InputRow):
    payment_option_id: str
    request_id: str
    payment_method: str
    payment_amount: Decimal
    number_of_payments: int
    first_payment_date: date
    payment_frequency_days: int | None = None
    financing_fee: Decimal = Decimal(0)
    total_payable_amount: Decimal


class Message(InputRow):
    message_id: str
    user_id: str
    request_id: str | None = None
    related_event_id: str | None = None
    sent_at: datetime
    source_type: str
    message_text: str


class ImageRef(InputRow):
    image_id: str
    user_id: str
    request_id: str | None = None
    related_event_id: str | None = None


class ExchangeRate(InputRow):
    rate_date: date
    from_currency: str
    to_currency: str
    rate: Decimal


# Structured outputs reject the look-ahead regex Pydantic emits for Decimal, so model-facing
# amounts are advertised as plain JSON numbers and still parsed into Decimal.
ModelDecimal = Annotated[Decimal, WithJsonSchema({"type": "number"})]


class EvidenceFact(BaseModel):
    """One financial fact the model read from a message. Code decides whether and how it applies."""
    change_type: Literal["amount_change", "date_change", "cancellation", "settled_confirmation", "not_yet_received",
                         "new_recurring_expense", "new_income_confirmed", "income_ended", "information_only"]
    subject_category: str | None
    counterparty: str | None
    event_id: str | None
    new_amount: ModelDecimal | None
    percent_change: ModelDecimal | None
    currency: str | None
    effective_date: date | None
    is_unverified_claim: bool
    requests_payment_from_user: bool
    confidence: Literal["high", "low"]


class ImageFact(BaseModel):
    """What the model read from a bill, receipt or screenshot."""
    total_amount: ModelDecimal | None
    currency: str | None
    document_date: date | None
    due_date: date | None
    amount_after_due_date: ModelDecimal | None
    balance_due: ModelDecimal | None
    document_type: str
    legible: bool
    visible_text: str


class OutputRow(BaseModel):
    request_id: str
    amount_safe_to_pay: str
    affordability_status: str
    recommended_payment_method: str
    payment_plan: str
    earliest_date_for_full_payment: str
    spending_changes_needed: str
    decision_explanation: str

    def as_list(self) -> list[str]:
        return [getattr(self, column) for column in OUTPUT_COLUMNS]
