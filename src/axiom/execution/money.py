"""Typed monetary units for the paper ledger (BUILD_SPEC §3).

Accounting uses quantized ``Decimal`` (cents for cash, explicit tick sizes for prices). Floating
point is reserved for scientific models. Mixing currencies is a type error, not a silent sum.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_EVEN, Decimal
from enum import StrEnum


class Currency(StrEnum):
    CAD = "CAD"
    USD = "USD"


CENT = Decimal("0.01")
QTY_QUANTUM = Decimal("0.000001")  # fractional-share precision where an instrument allows it


class CurrencyMismatchError(TypeError):
    pass


def dec(x: str | int | Decimal) -> Decimal:
    """Exact Decimal from a string/int (floats are refused: they carry binary rounding)."""
    if isinstance(x, float):
        raise TypeError("use str or Decimal for monetary values, not float")
    return x if isinstance(x, Decimal) else Decimal(x)


def cents(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_EVEN)


@dataclass(frozen=True, order=True)
class Money:
    currency: Currency
    amount: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.amount, Decimal):
            raise TypeError("Money.amount must be Decimal")
        if self.amount != cents(self.amount):
            raise ValueError(f"Money must be in whole cents, got {self.amount}")

    @staticmethod
    def of(amount: str | int | Decimal, currency: Currency | str) -> Money:
        return Money(Currency(currency), cents(dec(amount)))

    @staticmethod
    def zero(currency: Currency | str) -> Money:
        return Money(Currency(currency), Decimal("0.00"))

    def _check(self, other: Money) -> None:
        if not isinstance(other, Money):
            raise TypeError(f"cannot combine Money with {type(other).__name__}")
        if other.currency != self.currency:
            raise CurrencyMismatchError(f"{self.currency} vs {other.currency}")

    def __add__(self, other: Money) -> Money:
        self._check(other)
        return Money(self.currency, self.amount + other.amount)

    def __sub__(self, other: Money) -> Money:
        self._check(other)
        return Money(self.currency, self.amount - other.amount)

    def __neg__(self) -> Money:
        return Money(self.currency, -self.amount)

    def is_negative(self) -> bool:
        return self.amount < 0

    def __str__(self) -> str:
        return f"{self.currency} {self.amount:,.2f}"


def round_price(price: Decimal, tick: Decimal, *, adverse_for: str | None = None) -> Decimal:
    """Round to the instrument tick. ``adverse_for='BUY'`` rounds up, ``'SELL'`` rounds down."""
    if adverse_for == "BUY":
        mode = ROUND_CEILING
    elif adverse_for == "SELL":
        mode = ROUND_FLOOR
    else:
        mode = ROUND_HALF_EVEN
    return (price / tick).to_integral_value(rounding=mode) * tick


def floor_qty(qty: Decimal, fractional: bool) -> Decimal:
    q = Decimal(1) if not fractional else QTY_QUANTUM
    return (qty / q).to_integral_value(rounding=ROUND_FLOOR) * q


@dataclass(frozen=True)
class FxRate:
    """CAD per 1 unit of ``base`` (e.g. USDCAD = 1.25). Mid rate; costs are applied separately."""

    base: Currency
    quote: Currency
    rate: Decimal
    observed_at: str  # ISO UTC
    available_at: str  # ISO UTC
    source: str

    def convert(self, m: Money) -> Money:
        if m.currency == self.base:
            return Money(self.quote, cents(m.amount * self.rate))
        if m.currency == self.quote:
            return Money(self.base, cents(m.amount / self.rate))
        raise CurrencyMismatchError(f"{m.currency} not in {self.base}{self.quote}")


def fx_leg(
    from_ccy: str, to_ccy: str, from_amount: Decimal, cad_per_usd: Decimal, fee_cad: Decimal
) -> Decimal:
    """Amount received when converting between USD and CAD at a CAD-per-USD mid rate.

    The conversion fee is always charged in CAD: USD -> CAD deducts it from the CAD received;
    CAD -> USD deducts it from the CAD paid before converting. The same function is used by the
    simulator and by the ledger's invariant check, so the two cannot disagree on direction.
    """
    if (from_ccy, to_ccy) == ("USD", "CAD"):
        return cents(from_amount * cad_per_usd) - fee_cad
    if (from_ccy, to_ccy) == ("CAD", "USD"):
        return cents((from_amount - fee_cad) / cad_per_usd)
    raise CurrencyMismatchError(f"unsupported conversion {from_ccy}->{to_ccy}")


def fx_fee_base_cad(from_ccy: str, from_amount: Decimal, cad_per_usd: Decimal) -> Decimal:
    """The CAD amount the conversion fee is computed on (the CAD side of the trade)."""
    return cents(from_amount * cad_per_usd) if from_ccy == "USD" else from_amount
