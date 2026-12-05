from datetime import date
from decimal import Decimal

from buyorwait.money import convert, floor_cents, format_amount, parse_amount
from buyorwait.schemas import ExchangeRate

RATES = [ExchangeRate(rate_date=date(2026, 3, 20), from_currency="USD", to_currency="ZAR", rate=Decimal("18.50"))]


def test_format_amount():
    assert format_amount(Decimal("25256")) == "25256"
    assert format_amount(Decimal("23.5")) == "23.50"
    assert format_amount(Decimal("15952906.67")) == "15952906.67"
    assert format_amount(Decimal("25256.00")) == "25256"


def test_parse_amount():
    assert parse_amount("") is None
    assert parse_amount(" 12.30 ") == Decimal("12.30")


def test_convert_ec07():
    assert convert(Decimal("50.00"), "USD", "ZAR", date(2026, 3, 20), RATES) == Decimal("925.00")


def test_convert_inverse_direction():
    assert convert(Decimal("925"), "ZAR", "USD", date(2026, 3, 20), RATES) == Decimal("50.00")


def test_convert_missing_rate_ec08():
    assert convert(Decimal("50.00"), "USD", "ZAR", date(2026, 3, 21), RATES) is None


def test_convert_same_currency():
    assert convert(Decimal("10"), "ZAR", "ZAR", date(2026, 3, 21), []) == Decimal("10")


def test_floor_cents():
    assert floor_cents(Decimal("17229139.2099")) == Decimal("17229139.20")
    assert floor_cents(Decimal("-0.001")) == Decimal("-0.01")
