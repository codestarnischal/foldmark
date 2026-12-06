from decimal import Decimal

import pytest

from axiom.execution.money import (
    Currency,
    CurrencyMismatchError,
    FxRate,
    Money,
    floor_qty,
    round_price,
)
from axiom.execution.state import Mode


def test_money_is_cents_and_refuses_float_and_mixed_currency():
    assert Money.of("1.005", "CAD").amount == Decimal("1.00")  # banker's rounding to cents
    with pytest.raises(TypeError):
        Money.of(1.1, "CAD")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        Money(Currency.CAD, Decimal("1.001"))
    with pytest.raises(CurrencyMismatchError):
        Money.of("1", "CAD") + Money.of("1", "USD")
    assert (Money.of("2.50", "USD") - Money.of("0.75", "USD")).amount == Decimal("1.75")


def test_adverse_tick_rounding_and_fractional_floor():
    assert round_price(Decimal("12.527514"), Decimal("0.01"), adverse_for="BUY") == Decimal("12.53")
    assert round_price(Decimal("12.527514"), Decimal("0.01"), adverse_for="SELL") == Decimal(
        "12.52"
    )
    assert floor_qty(Decimal("19.97"), fractional=False) == Decimal("19")
    assert floor_qty(Decimal("5.5880009"), fractional=True) == Decimal("5.588000")


def test_fx_conversion_both_directions():
    fx = FxRate(Currency.USD, Currency.CAD, Decimal("1.25"), "t", "t", "fixture")
    assert fx.convert(Money.of("112.00", "USD")) == Money.of("140.00", "CAD")
    assert fx.convert(Money.of("140.00", "CAD")) == Money.of("112.00", "USD")


def test_live_mode_is_not_representable():
    with pytest.raises(ValueError):
        Mode("LIVE")
    assert {m.value for m in Mode} == {"DEMO", "PRACTICE"}
