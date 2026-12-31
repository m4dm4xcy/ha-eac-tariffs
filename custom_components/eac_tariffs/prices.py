"""Pick the prices that apply on a given day."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

TARIFF_SINGLE = "01"
TARIFF_TWO_RATE = "02"
PERIOD_STANDARD = "standard"
PERIOD_ECONOMY = "economy"


@dataclass(frozen=True, kw_only=True)
class Prices:
    """All charges in force. EUR per kWh, except the two charges per bill."""

    generation: Decimal
    network: Decimal
    ancillary: Decimal
    fuel: Decimal
    pso: Decimal
    res_fund: Decimal
    vat: Decimal
    meter_reading: Decimal
    supply: Decimal
    fuel_month: str
    vat_confirmed: bool
    res_fund_confirmed: bool

    @property
    def total(self) -> Decimal:
        """Price of one more kWh from the grid that no solar credit covers."""
        before_vat = (
            self.generation + self.fuel + self.network + self.ancillary + self.pso
        )
        return before_vat * (1 + self.vat) + self.res_fund


def period_at(when: datetime) -> str:
    """Return the two-rate tariff period at a local time."""
    return PERIOD_STANDARD if 9 <= when.hour < 23 else PERIOD_ECONOMY


def _dated(entries: list[dict[str, Any]], day: date) -> tuple[Decimal, bool]:
    """Return the rate for a day, and whether its dates really cover that day.

    After the last known end date the last rate is kept but flagged.
    """
    started = [e for e in entries if e["from"] is None or e["from"] <= day.isoformat()]
    entry = started[-1] if started else entries[0]
    covered = bool(started) and (not entry.get("to") or day.isoformat() <= entry["to"])
    return Decimal(entry["rate"]), covered


def prices_on(
    sources: dict[str, Any],
    tariff: str,
    day: date,
    *,
    period: str = PERIOD_STANDARD,
    pso_day: date | None = None,
) -> Prices:
    """Return the prices for a bill issued on a day.

    pso_day: day that decides the public service charge, if not the same day.
    """
    charges = sources["tariffs"][tariff]
    per_kwh = charges[period if tariff == TARIFF_TWO_RATE else PERIOD_STANDARD]
    # The newest published month up to this one. Never a future month.
    # A clock that is behind can be before all of them: then use the oldest.
    months = sources["fuel"]
    month = max((m for m in months if m <= f"{day:%Y-%m}"), default=min(months))
    vat, vat_confirmed = _dated(sources["rates"]["vat"], day)
    res_fund, res_confirmed = _dated(sources["rates"]["res_fund"], day)
    return Prices(
        generation=Decimal(per_kwh["generation"]),
        network=Decimal(per_kwh["network"]),
        ancillary=Decimal(per_kwh["ancillary"]),
        fuel=Decimal(sources["fuel"][month]),
        pso=_dated(sources["pso"], pso_day or day)[0],
        res_fund=res_fund,
        vat=vat,
        meter_reading=Decimal(charges["meter_reading"]),
        supply=Decimal(charges["supply"]),
        fuel_month=month,
        vat_confirmed=vat_confirmed,
        res_fund_confirmed=res_confirmed,
    )
