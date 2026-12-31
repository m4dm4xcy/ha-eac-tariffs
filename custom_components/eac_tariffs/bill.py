"""Work out an EAC bill, including net metering.

The formula and the rounding match real tariff 01 bills to the cent.
"""

from __future__ import annotations

from calendar import monthrange
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from .prices import Prices

ZERO = Decimal(0)


@dataclass(frozen=True, kw_only=True)
class Bill:
    """A bill. Money in EUR, energy in kWh."""

    net: Decimal
    credit_out: Decimal
    lines: dict[str, Decimal]
    before_vat: Decimal
    vat: Decimal
    res_fund: Decimal
    total: Decimal


def _cents(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), ROUND_HALF_UP)


def calculate_bill(
    prices: Prices,
    *,
    imported: Decimal,
    exported: Decimal = ZERO,
    credit_in: Decimal = ZERO,
    one_off: Decimal = ZERO,
) -> Bill:
    """Calculate a bill. one_off is an extra charge in EUR before VAT."""
    balance = credit_in + exported - imported
    net = max(ZERO, -balance)
    # EAC rounds each line to the cent before adding up.
    lines = {
        "generation": _cents(net * prices.generation),
        "fuel": _cents(net * prices.fuel),
        "network": _cents(imported * prices.network),
        "ancillary": _cents(imported * prices.ancillary),
        "public_service": _cents(imported * prices.pso),
        "meter_reading": _cents(prices.meter_reading),
        "supply": _cents(prices.supply),
        "one_off": _cents(one_off),
    }
    before_vat = sum(lines.values(), ZERO)
    vat = _cents(before_vat * prices.vat)
    res_fund = _cents(net * prices.res_fund)  # no VAT on the RES fund
    return Bill(
        net=net,
        credit_out=max(ZERO, balance),
        lines=lines,
        before_vat=before_vat,
        vat=vat,
        res_fund=res_fund,
        total=before_vat + vat + res_fund,
    )


def expected_end(start: date) -> date:
    """Return the same day two months later. EAC reads within a few days of it."""
    years, month = divmod(start.month + 1, 12)
    year, month = start.year + years, month + 1
    return date(year, month, min(start.day, monthrange(year, month)[1]))
