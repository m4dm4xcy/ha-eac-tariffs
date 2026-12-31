"""Fetch prices once a day, and read meter usage from the recorder."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
import random
from typing import Any

from aiohttp import ClientError, ClientTimeout
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import (
    statistic_during_period,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    BILL_UPDATE_EVERY,
    CONF_BILLING_START,
    CONF_EXPORT_SENSOR,
    CONF_IMPORT_SENSOR,
    DOMAIN,
    LOGGER,
    MAX_PAGE_BYTES,
    RATES_URL,
    RETRY_EVERY,
    SETUP_RETRY_EVERY,
    SOURCE_NAMES,
    SOURCE_URLS,
    UPDATE_EVERY,
    WARN_AFTER,
)
from .parsers import (
    ParseError,
    merge_fuel,
    parse_fuel,
    parse_pso,
    parse_rates_file,
    parse_tariffs,
)
from .prices import prices_on

type EacConfigEntry = ConfigEntry[EacData]

ISSUE_RATES = "rates_expired"
ISSUE_HISTORY = "history_missing"


@dataclass
class EacData:
    """Runtime data of the integration."""

    prices: PriceCoordinator
    usage: UsageCoordinator | None


def price_store(hass: HomeAssistant) -> Store[dict[str, Any]]:
    """Return the store with the last good prices."""
    return Store(hass, 1, DOMAIN)


def _read_shipped_rates(today: date) -> dict[str, Any]:
    path = Path(__file__).with_name("rates.json")
    return parse_rates_file(json.loads(path.read_text(encoding="utf-8")), today)


class PriceCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Keep the last good copy of every price source."""

    config_entry: EacConfigEntry

    def __init__(self, hass: HomeAssistant, entry: EacConfigEntry) -> None:
        """Initialize."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name="EAC prices",
            update_interval=UPDATE_EVERY,
        )
        self._store = price_store(hass)
        self._sources: dict[str, Any] = {}
        self._last_success: dict[str, str] = {}
        self.failed: set[str] = set()

    @property
    def last_success(self) -> datetime | None:
        """When every EAC page had last been read."""
        times = [dt_util.parse_datetime(t) for t in self._last_success.values()]
        if len(times) < len(SOURCE_URLS) or None in times:
            return None
        return min(t for t in times if t)

    async def async_load(self) -> bool:
        """Load the prices kept from before a restart. True if complete."""
        if stored := await self._store.async_load():
            self._sources = stored["sources"]
            self._last_success = stored["last_success"]
        # date.max: the shipped file was checked before release, and must load
        # even when the clock is behind.
        shipped = await self.hass.async_add_executor_job(_read_shipped_rates, date.max)
        self._use_newest_rates(shipped)
        if (last := self.last_success) is None:
            return False
        self.data = dict(self._sources)
        # Do not read the pages again at every restart, only when it is time.
        wait = last + UPDATE_EVERY - dt_util.utcnow()
        soon = timedelta(seconds=random.randint(60, 600))
        self.update_interval = max(soon, min(wait, UPDATE_EVERY))
        self._update_issues()
        return True

    def _use_newest_rates(self, rates: dict[str, Any]) -> None:
        current = self._sources.get("rates")
        if current is None or rates["updated"] >= current["updated"]:
            self._sources["rates"] = rates

    async def _async_update_data(self) -> dict[str, Any]:
        today = dt_util.now().date()
        parsers: dict[str, Callable[[str], Any]] = {
            "fuel": lambda html: merge_fuel(
                self._sources.get("fuel", {}), parse_fuel(html, today), today
            ),
            "tariffs": parse_tariffs,
            "pso": parse_pso,
        }
        self.failed = set()
        for source, parser in parsers.items():
            try:
                html = await self._async_get(SOURCE_URLS[source])
                result = await self.hass.async_add_executor_job(parser, html)
            except (ClientError, TimeoutError, ParseError) as err:
                LOGGER.debug("Could not read %s: %s", source, err)
                self.failed.add(source)
            except Exception:
                # A page can be odd in ways nobody thought of. It must not stop
                # the other sources, or the warning about this one.
                LOGGER.debug("Could not read %s", source, exc_info=True)
                self.failed.add(source)
            else:
                self._sources[source] = result
                self._last_success[source] = dt_util.utcnow().isoformat()

        try:
            text = await self._async_get(RATES_URL)
            self._use_newest_rates(parse_rates_file(json.loads(text), today))
        except (ClientError, TimeoutError, ValueError) as err:
            # Not a problem by itself: a good copy is always at hand.
            LOGGER.debug("Could not read the rates file: %s", err)

        await self._store.async_save(
            {"sources": self._sources, "last_success": self._last_success}
        )
        # A different time for every home, so that EAC does not get all at once.
        spread = random.uniform(0.9, 1.1)
        self.update_interval = (RETRY_EVERY if self.failed else UPDATE_EVERY) * spread

        if missing := set(SOURCE_URLS) - set(self._sources):
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="no_prices",
                translation_placeholders={
                    "sources": ", ".join(SOURCE_NAMES[s] for s in sorted(missing))
                },
                # Otherwise a failed set-up is tried again every minute or so.
                retry_after=SETUP_RETRY_EVERY.total_seconds(),
            )
        self._update_issues()
        return dict(self._sources)

    async def _async_get(self, url: str) -> str:
        session = async_get_clientsession(self.hass)
        async with session.get(url, timeout=ClientTimeout(total=60)) as response:
            response.raise_for_status()
            body = bytearray()
            async for chunk in response.content.iter_chunked(65536):
                body += chunk
                if len(body) > MAX_PAGE_BYTES:
                    raise ParseError("the page is far too large")
            return body.decode("utf-8")

    def _update_issues(self) -> None:
        """Show or clear the warnings on the Repairs page."""
        now = dt_util.utcnow()
        for source, url in SOURCE_URLS.items():
            last = dt_util.parse_datetime(
                self._last_success[source], raise_on_error=True
            )
            if now - last < WARN_AFTER:
                ir.async_delete_issue(self.hass, DOMAIN, f"source_{source}")
                continue
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                f"source_{source}",
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                learn_more_url=url,
                translation_key="source_failing",
                translation_placeholders={
                    "source": SOURCE_NAMES[source],
                    "since": dt_util.as_local(last).date().isoformat(),
                },
            )

        prices = prices_on(self._sources, "01", dt_util.now().date())
        if prices.vat_confirmed and prices.res_fund_confirmed:
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_RATES)
        else:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                ISSUE_RATES,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_RATES,
                translation_placeholders={
                    "vat": f"{(prices.vat * 100).normalize():f}",
                    "res_fund": f"{prices.res_fund:f}",
                },
            )


@dataclass(frozen=True)
class Usage:
    """Energy in kWh since the start of the billing period."""

    imported: Decimal
    exported: Decimal


class UsageCoordinator(DataUpdateCoordinator[Usage]):
    """Read import and export since the billing start from the statistics."""

    config_entry: EacConfigEntry

    def __init__(self, hass: HomeAssistant, entry: EacConfigEntry) -> None:
        """Initialize."""
        super().__init__(
            hass,
            LOGGER,
            config_entry=entry,
            name="EAC usage",
            update_interval=BILL_UPDATE_EVERY,
        )
        self.billing_start = date.fromisoformat(entry.options[CONF_BILLING_START])
        self.start = dt_util.start_of_local_day(self.billing_start)

    async def _async_update_data(self) -> Usage:
        options = self.config_entry.options
        # One after the other, to go easy on a small computer.
        imported = await self._async_change(options[CONF_IMPORT_SENSOR])
        exported = Decimal(0)
        if export_sensor := options.get(CONF_EXPORT_SENSOR):
            exported = await self._async_change(export_sensor)
        return Usage(imported, exported)

    async def _async_change(self, entity_id: str) -> Decimal:
        change, complete = await get_instance(self.hass).async_add_executor_job(
            self._read_change, entity_id
        )
        issue_id = f"{ISSUE_HISTORY}_{entity_id}"
        if complete:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        else:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_HISTORY,
                translation_placeholders={
                    "entity": entity_id,
                    "start": self.billing_start.isoformat(),
                },
            )
        if change is None:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="no_history",
                translation_placeholders={"entity": entity_id},
            )
        if change < 0:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="went_backwards",
                translation_placeholders={"entity": entity_id},
            )
        return Decimal(str(round(change, 3)))

    def _read_change(self, entity_id: str) -> tuple[float | None, bool]:
        """Return the change since the start, and whether history goes back that far."""
        units = {"energy": UnitOfEnergy.KILO_WATT_HOUR}
        change = statistic_during_period(
            self.hass, self.start, None, entity_id, {"change"}, units
        ).get("change")
        first_day = self.start + timedelta(days=1)
        if dt_util.utcnow() < first_day:
            return change, True
        rows = statistics_during_period(
            self.hass, self.start, first_day, {entity_id}, "hour", units, {"sum"}
        )
        return change, bool(rows.get(entity_id))
