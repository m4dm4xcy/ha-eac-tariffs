"""Test set-up."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import async_import_statistics
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.eac_tariffs.const import DOMAIN, RATES_URL, SOURCE_URLS

from .helpers import page

IMPORT = "sensor.grid_import"
EXPORT = "sensor.grid_export"
PAGES = {
    "fuel": "fuel_price_adjustment",
    "tariffs": "kwh_price_calculation",
    "pso": "public_service_obligations",
}


@pytest.fixture(autouse=True)
def _setup(recorder_mock, enable_custom_integrations) -> None:
    """Every test has a recorder and may load this integration."""


@pytest.fixture(autouse=True)
async def _time(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await hass.config.async_set_time_zone("Asia/Nicosia")
    freezer.move_to("2026-12-29T10:00:00+00:00")


@pytest.fixture
def serve(aioclient_mock: AiohttpClientMocker) -> Callable[..., None]:
    """Serve the saved pages, with some of them broken."""

    def _serve(broken: tuple[str, ...] = (), rates: str | None = None) -> None:
        aioclient_mock.clear_requests()
        for source, url in SOURCE_URLS.items():
            if source in broken:
                aioclient_mock.get(url, text="<p>Down for maintenance</p>")
            else:
                aioclient_mock.get(url, text=page(PAGES[source]))
        if rates is None:
            aioclient_mock.get(RATES_URL, status=404)
        else:
            aioclient_mock.get(RATES_URL, text=rates)

    _serve()
    return _serve


@pytest.fixture
def make_entry(hass: HomeAssistant) -> Callable[..., MockConfigEntry]:
    """Return a function that adds a config entry."""

    def _make(**options: object) -> MockConfigEntry:
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="EAC",
            options={"tariff": "01", "starting_credit": 0, **options},
        )
        entry.add_to_hass(hass)
        return entry

    return _make


async def add_history(
    hass: HomeAssistant,
    entity_id: str,
    first: datetime,
    total: float,
    unit: str = "kWh",
) -> None:
    """Add hourly statistics rising evenly from 1000 until now."""
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    hours = int((now - first) / timedelta(hours=1))
    async_import_statistics(
        hass,
        StatisticMetaData(
            has_sum=True,
            mean_type=StatisticMeanType.NONE,
            name=None,
            source="recorder",
            statistic_id=entity_id,
            unit_class="energy",
            unit_of_measurement=unit,
        ),
        [
            StatisticData(
                start=first + timedelta(hours=i),
                state=1000 + total * (i + 1) / hours,
                sum=total * (i + 1) / hours,
            )
            for i in range(hours)
        ],
    )
    await get_instance(hass).async_block_till_done()
