"""Price and bill sensors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfEnergy,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .bill import Bill, calculate_bill, expected_end
from .const import CONF_EXPORT_SENSOR, CONF_STARTING_CREDIT, CONF_TARIFF
from .coordinator import EacConfigEntry, PriceCoordinator, UsageCoordinator
from .entity import EacEntity
from .prices import (
    PERIOD_ECONOMY,
    PERIOD_STANDARD,
    TARIFF_SINGLE,
    TARIFF_TWO_RATE,
    Prices,
    period_at,
    prices_on,
)

PARALLEL_UPDATES = 0

EUR = "EUR"
EUR_PER_KWH = f"{EUR}/{UnitOfEnergy.KILO_WATT_HOUR}"


@dataclass(frozen=True, kw_only=True)
class PriceDescription(SensorEntityDescription):
    """Describe a price sensor. period is None for the one in force now."""

    value: Callable[[Prices], Decimal]
    period: str | None = None


def _per_kwh(
    key: str, value: Callable[[Prices], Decimal], period: str | None = None
) -> PriceDescription:
    return PriceDescription(
        key=key,
        value=value,
        period=period,
        native_unit_of_measurement=EUR_PER_KWH,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=5,
    )


def _per_bill(key: str, value: Callable[[Prices], Decimal]) -> PriceDescription:
    return PriceDescription(
        key=key,
        value=value,
        native_unit_of_measurement=EUR,
        device_class=SensorDeviceClass.MONETARY,
        suggested_display_precision=2,
    )


PRICES = (
    _per_kwh("total", lambda p: p.total),
    _per_kwh("generation", lambda p: p.generation),
    _per_kwh("fuel", lambda p: p.fuel),
    _per_kwh("network", lambda p: p.network),
    _per_kwh("ancillary", lambda p: p.ancillary),
    _per_kwh("public_service", lambda p: p.pso),
    _per_kwh("res_fund", lambda p: p.res_fund),
    PriceDescription(
        key="vat",
        value=lambda p: p.vat * 100,
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=0,
    ),
    _per_bill("meter_reading", lambda p: p.meter_reading),
    _per_bill("supply", lambda p: p.supply),
)
TWO_RATE_PRICES = (
    _per_kwh("total_standard", lambda p: p.total, PERIOD_STANDARD),
    _per_kwh("total_economy", lambda p: p.total, PERIOD_ECONOMY),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EacConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors."""
    data = entry.runtime_data
    descriptions = PRICES
    if entry.options[CONF_TARIFF] == TARIFF_TWO_RATE:
        descriptions += TWO_RATE_PRICES
    entities: list[SensorEntity] = [
        PriceSensor(data.prices, entry, description) for description in descriptions
    ]
    entities.append(LastReadSensor(data.prices, entry, "last_read"))
    if data.usage:
        entities.append(BillSensor(data.usage, entry, "bill"))
        entities.append(CreditSensor(data.usage, entry, "credit"))
        entities.append(EnergySensor(data.usage, entry, "imported"))
        if entry.options.get(CONF_EXPORT_SENSOR):
            entities.append(EnergySensor(data.usage, entry, "exported"))
        entities.append(
            DaysLeftSensor(data.prices, entry, "days_left", data.usage.billing_start)
        )
    async_add_entities(entities)


class PriceSensor(EacEntity[PriceCoordinator], SensorEntity):
    """One charge, or the total per kWh."""

    entity_description: PriceDescription

    def __init__(
        self,
        coordinator: PriceCoordinator,
        entry: EacConfigEntry,
        description: PriceDescription,
    ) -> None:
        """Initialize."""
        super().__init__(coordinator, entry, description.key)
        self.entity_description = description

    @property
    def _prices(self) -> Prices:
        now = dt_util.now()
        return prices_on(
            self.coordinator.data,
            self._entry.options[CONF_TARIFF],
            now.date(),
            period=self.entity_description.period or period_at(now),
        )

    @property
    def native_value(self) -> Decimal:
        """Return the price in force now."""
        return round(self.entity_description.value(self._prices), 6)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Say which month the fuel price is from."""
        if self.entity_description.key in ("fuel", "total"):
            return {"fuel_month": self._prices.fuel_month}
        return None


class LastReadSensor(EacEntity[PriceCoordinator], SensorEntity):
    """When all EAC pages were last read without a problem."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> datetime | None:
        """Return the time."""
        return self.coordinator.last_success


class _BillEntity(EacEntity[UsageCoordinator], SensorEntity):
    """Something worked out from the meters and the prices."""

    async def async_added_to_hass(self) -> None:
        """Also follow the prices."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self._entry.runtime_data.prices.async_add_listener(
                self._handle_coordinator_update
            )
        )

    @property
    def _prices(self) -> Prices:
        # As if the bill was issued today: today decides fuel price and VAT.
        # EAC says a new public service charge is for periods starting on or
        # after its date, so the billing start decides that one.
        return prices_on(
            self._entry.runtime_data.prices.data,
            TARIFF_SINGLE,
            dt_util.now().date(),
            pso_day=self.coordinator.billing_start,
        )

    @property
    def _bill(self) -> Bill:
        return calculate_bill(
            self._prices,
            imported=self.coordinator.data.imported,
            exported=self.coordinator.data.exported,
            credit_in=Decimal(str(self._entry.options.get(CONF_STARTING_CREDIT, 0))),
        )


class BillSensor(_BillEntity):
    """The bill so far."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = EUR
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2

    @property
    def last_reset(self) -> datetime:
        """Return the start of the billing period."""
        return self.coordinator.start

    @property
    def native_value(self) -> Decimal:
        """Return the total to pay if the bill was issued now."""
        return self._bill.total

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Show every line, for comparing with the paper bill."""
        bill = self._bill
        usage = self.coordinator.data
        lines = {k: float(v) for k, v in bill.lines.items() if k != "one_off"}
        return {
            "import_kwh": float(usage.imported),
            "export_kwh": float(usage.exported),
            "net_kwh": float(bill.net),
            **{f"{name}_eur": value for name, value in lines.items()},
            "before_vat_eur": float(bill.before_vat),
            "vat_eur": float(bill.vat),
            "res_fund_eur": float(bill.res_fund),
            "fuel_month": self._prices.fuel_month,
        }


class CreditSensor(_BillEntity):
    """Solar credit left to carry over."""

    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 0

    @property
    def native_value(self) -> Decimal:
        """Return the credit."""
        return self._bill.credit_out


class EnergySensor(EacEntity[UsageCoordinator], SensorEntity):
    """Import or export since the billing start."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 0

    def __init__(
        self, coordinator: UsageCoordinator, entry: EacConfigEntry, key: str
    ) -> None:
        """Initialize. The key is also the name of the field in Usage."""
        super().__init__(coordinator, entry, key)
        self._key = key

    @property
    def last_reset(self) -> datetime:
        """Return the start of the billing period."""
        return self.coordinator.start

    @property
    def native_value(self) -> Decimal:
        """Return the energy."""
        return getattr(self.coordinator.data, self._key)


class DaysLeftSensor(EacEntity[PriceCoordinator], SensorEntity):
    """Days until the bill is expected.

    Follows the prices because those are refreshed at midnight, and because it
    does not depend on the meters.
    """

    _attr_native_unit_of_measurement = UnitOfTime.DAYS
    _attr_suggested_display_precision = 0

    def __init__(
        self,
        coordinator: PriceCoordinator,
        entry: EacConfigEntry,
        key: str,
        billing_start: date,
    ) -> None:
        """Initialize."""
        super().__init__(coordinator, entry, key)
        self._end = expected_end(billing_start)

    @property
    def native_value(self) -> int:
        """Return the days left; 0 until the new billing start is entered."""
        return max(0, (self._end - dt_util.now().date()).days)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Show the date the days count down to."""
        return {"expected_end": self._end.isoformat()}
