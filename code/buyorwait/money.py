"""Decimal money helpers: parsing, output formatting and dated currency conversion."""
from datetime import date
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal, InvalidOperation

from buyorwait.schemas import ExchangeRate

CENT = Decimal("0.01")


def parse_amount(text: str) -> Decimal | None:
    """Blank text is an unknown amount (None), never zero."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def floor_cents(value: Decimal) -> Decimal:
    """Round down to whole cents, so a 'safe' amount is never rounded up (OD-3)."""
    return value.quantize(CENT, rounding=ROUND_FLOOR)


def round_cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def format_amount(value: Decimal) -> str:
    """Whole numbers without decimals, others with exactly two (OD-3, matches the samples)."""
    cents = round_cents(value)
    if cents == cents.to_integral_value():
        return str(cents.quantize(Decimal(1)))
    return f"{cents:.2f}"


def format_display(value: Decimal) -> str:
    """Amount for explanations: thousands separators, decimals only when needed."""
    cents = round_cents(value)
    if cents == cents.to_integral_value():
        return f"{cents.quantize(Decimal(1)):,}"
    return f"{cents:,.2f}"


def convert(
    amount: Decimal, from_ccy: str, to_ccy: str, on: date, rates: list[ExchangeRate]
) -> Decimal | None:
    """Convert with the rate for exactly `on`. Uses the stated direction, or 1/rate when only
    the inverse row exists. Returns None when no rate exists for that date (amount unknown)."""
    if from_ccy == to_ccy:
        return amount
    for rate in rates:
        if rate.rate_date == on and rate.from_currency == from_ccy and rate.to_currency == to_ccy:
            return round_cents(amount * rate.rate)
    for rate in rates:
        if rate.rate_date == on and rate.from_currency == to_ccy and rate.to_currency == from_ccy:
            return round_cents(amount / rate.rate)
    return None
