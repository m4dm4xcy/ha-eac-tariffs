"""Tests of the integration inside Home Assistant."""

from datetime import UTC, datetime, timedelta
import json
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er, issue_registry as ir
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.eac_tariffs.const import DOMAIN, RATES_URL, SOURCE_URLS
from custom_components.eac_tariffs.coordinator import PriceCoordinator

from .conftest import EXPORT, IMPORT, add_history
from .helpers import ROOT, rates_file

START = datetime(2026, 11, 14, 22, tzinfo=UTC)  # 15 November, midnight in Cyprus


def value(hass: HomeAssistant, key: str, platform: str = "sensor"):
    """Return the state of one of our entities."""
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"{entry.entry_id}_{key}"
    )
    assert entity_id, key
    return hass.states.get(entity_id)


async def setup(hass: HomeAssistant, entry) -> None:
    """Set up the entry."""
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def press(hass: HomeAssistant) -> None:
    """Press the refresh button."""
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": value(hass, "refresh", "button").entity_id},
        blocking=True,
    )
    await hass.async_block_till_done()


async def test_prices(hass: HomeAssistant, serve, make_entry) -> None:
    """All price sensors for tariff 01, and no bill without meters."""
    entry = make_entry()
    await setup(hass, entry)
    expected = {
        "total": 0.335775,
        "generation": 0.1789,
        "fuel": 0.096314,
        "network": 0.0393,
        "ancillary": 0,
        "public_service": 0.00051,
        "res_fund": 0.005,
        "vat": 5,
        "meter_reading": 0.94,
        "supply": 8,
    }
    for key, price in expected.items():
        assert float(value(hass, key).state) == pytest.approx(price), key
    assert value(hass, "total").attributes["unit_of_measurement"] == "EUR/kWh"
    assert value(hass, "fuel").attributes["fuel_month"] == "2026-12"
    unique_ids = {
        e.unique_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    assert not any(u.endswith(("_bill", "_credit", "_economy")) for u in unique_ids)
    assert not [i for d, i in ir.async_get(hass).issues if d == DOMAIN]


async def test_two_rates_change_with_the_clock(
    hass: HomeAssistant, serve, make_entry, freezer
) -> None:
    """Tariff 02 switches at 23:00."""
    await setup(hass, make_entry(tariff="02"))
    standard = float(value(hass, "total_standard").state)
    economy = float(value(hass, "total_economy").state)
    assert standard > economy
    assert float(value(hass, "total").state) == standard
    freezer.move_to("2026-12-29T21:00:01+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert float(value(hass, "total").state) == economy


async def test_public_service_changes_at_midnight(
    hass: HomeAssistant, serve, make_entry, freezer
) -> None:
    """The announced rate takes over on its date without reading any page."""
    freezer.move_to("2026-12-31T21:50:00+00:00")
    await setup(hass, make_entry())
    assert float(value(hass, "public_service").state) == 0.00051
    serve(broken=("pso", "fuel", "tariffs"))
    freezer.move_to("2026-12-31T22:00:01+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert float(value(hass, "public_service").state) == 0.00065


async def test_bill(hass: HomeAssistant, serve, make_entry) -> None:
    """The bill uses only energy since the billing start."""
    await add_history(hass, IMPORT, START - timedelta(days=5), 938)
    await add_history(hass, EXPORT, START - timedelta(days=5), 469_000, unit="Wh")
    await setup(
        hass,
        make_entry(
            import_sensor=IMPORT,
            export_sensor=EXPORT,
            billing_start="2026-11-15",
            starting_credit=1000,
        ),
    )
    bill = value(hass, "bill")
    # 49.5 days of history; 44.5 days of them are in this period.
    imported = bill.attributes["import_kwh"]
    assert imported == pytest.approx(938 * 1068 / 1188, abs=2)
    assert bill.attributes["export_kwh"] == pytest.approx(imported / 2, abs=1)
    assert bill.attributes["net_kwh"] == 0
    assert bill.attributes["generation_eur"] == 0
    assert bill.attributes["last_reset"].startswith("2026-11-15T00:00:00")
    lines = sum(
        bill.attributes[f"{line}_eur"]
        for line in ("network", "public_service", "meter_reading", "supply")
    )
    assert float(bill.state) == pytest.approx(lines * 1.05, abs=0.01)
    assert float(value(hass, "credit").state) == pytest.approx(
        1000 - imported / 2, abs=1
    )
    for key, attribute in (("imported", "import_kwh"), ("exported", "export_kwh")):
        energy = value(hass, key)
        assert float(energy.state) == bill.attributes[attribute]
        assert energy.attributes["last_reset"] == bill.attributes["last_reset"]
        assert energy.attributes["unit_of_measurement"] == "kWh"
    assert not [i for d, i in ir.async_get(hass).issues if d == DOMAIN]


async def test_days_left(hass: HomeAssistant, serve, make_entry, freezer) -> None:
    """Counts down at midnight, stops at 0, and needs no meter history."""
    await setup(hass, make_entry(import_sensor=IMPORT, billing_start="2026-12-01"))
    days = value(hass, "days_left")
    assert (days.state, days.attributes["expected_end"]) == ("34", "2027-02-01")
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert not er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_exported"
    )
    freezer.move_to("2026-12-29T22:00:00+00:00")  # midnight in Cyprus
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert value(hass, "days_left").state == "33"
    freezer.move_to("2027-02-01T22:00:00+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert value(hass, "days_left").state == "0"


async def test_bill_warns_when_history_is_too_short(
    hass: HomeAssistant, serve, make_entry
) -> None:
    """A bill that must be too low is not shown silently."""
    await add_history(hass, IMPORT, START + timedelta(days=10), 100)
    await setup(hass, make_entry(import_sensor=IMPORT, billing_start="2026-11-15"))
    assert float(value(hass, "bill").state) > 0
    assert ir.async_get(hass).async_get_issue(DOMAIN, f"history_missing_{IMPORT}")


async def test_no_history_leaves_prices_working(
    hass: HomeAssistant, serve, make_entry
) -> None:
    """Without any history the bill is unavailable, the prices are fine."""
    entry = make_entry(import_sensor=IMPORT, billing_start="2026-11-15")
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert value(hass, "bill").state == "unavailable"
    assert float(value(hass, "total").state) == pytest.approx(0.335775)


async def test_last_good_prices_survive_restart_and_failure(
    hass: HomeAssistant, serve, make_entry, freezer, aioclient_mock
) -> None:
    """A broken page keeps the old price, warns after days, then recovers."""
    entry = make_entry()
    await setup(hass, entry)
    issues = ir.async_get(hass)

    serve(broken=("fuel",))
    # A reload uses the kept prices without reading any page.
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert aioclient_mock.call_count == 0
    assert float(value(hass, "fuel").state) == 0.096314

    with pytest.raises(HomeAssistantError):
        await press(hass)
    assert float(value(hass, "fuel").state) == 0.096314
    assert not issues.async_get_issue(DOMAIN, "source_fuel")
    # It tries again after hours, not after a day.
    assert entry.runtime_data.prices.update_interval < timedelta(hours=3)

    freezer.tick(timedelta(days=3, minutes=1))
    with pytest.raises(HomeAssistantError):
        await press(hass)
    assert issues.async_get_issue(DOMAIN, "source_fuel")
    assert not issues.async_get_issue(DOMAIN, "source_pso")
    assert float(value(hass, "fuel").state) == 0.096314

    serve()
    await press(hass)
    assert not issues.async_get_issue(DOMAIN, "source_fuel")
    assert entry.runtime_data.prices.update_interval > timedelta(hours=20)


async def test_daily_update(
    hass: HomeAssistant, serve, make_entry, freezer, aioclient_mock
) -> None:
    """The pages are read again after about a day."""
    await setup(hass, make_entry())
    aioclient_mock.mock_calls.clear()
    freezer.tick(timedelta(hours=20))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 0
    freezer.tick(timedelta(hours=7))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert aioclient_mock.call_count == 4


async def test_nothing_known_yet(hass: HomeAssistant, serve, make_entry) -> None:
    """Without a full set of prices, set-up is retried instead of guessing."""
    serve(broken=("pso",))
    entry = make_entry()
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_failed_setup_does_not_hammer_eac(
    hass: HomeAssistant, serve, make_entry
) -> None:
    """Home Assistant is asked to wait half an hour before trying again."""
    serve(broken=("pso",))
    prices = PriceCoordinator(hass, make_entry())
    assert not await prices.async_load()
    await prices.async_refresh()
    assert prices.last_exception.retry_after == 1800


async def test_a_reader_that_crashes_only_fails_its_own_source(
    hass: HomeAssistant, serve, make_entry, freezer
) -> None:
    """An unforeseen error still keeps prices, reads the rest and warns."""
    entry = make_entry()
    await setup(hass, entry)
    freezer.tick(timedelta(days=4))
    with (
        patch(
            "custom_components.eac_tariffs.coordinator.parse_tariffs",
            side_effect=RuntimeError,
        ),
        pytest.raises(HomeAssistantError),
    ):
        await press(hass)
    assert entry.runtime_data.prices.failed == {"tariffs"}
    assert float(value(hass, "generation").state) == 0.1789
    assert ir.async_get(hass).async_get_issue(DOMAIN, "source_tariffs")
    assert not ir.async_get(hass).async_get_issue(DOMAIN, "source_fuel")


async def test_huge_page_is_refused(
    hass: HomeAssistant, serve, make_entry, aioclient_mock
) -> None:
    """A page that never ends cannot fill the memory."""
    entry = make_entry()
    await setup(hass, entry)
    aioclient_mock.clear_requests()
    for url in (*SOURCE_URLS.values(), RATES_URL):
        aioclient_mock.get(url, text="x" * 5_000_001)
    with pytest.raises(HomeAssistantError):
        await press(hass)
    assert entry.runtime_data.prices.failed == set(SOURCE_URLS)
    assert float(value(hass, "total").state) == pytest.approx(0.335775)


async def test_meter_that_goes_backwards(
    hass: HomeAssistant, serve, make_entry
) -> None:
    """A replaced meter gives no bill rather than a wrong one."""
    await add_history(hass, IMPORT, START - timedelta(days=5), -500)
    await setup(hass, make_entry(import_sensor=IMPORT, billing_start="2026-11-15"))
    assert value(hass, "bill").state == "unavailable"
    assert float(value(hass, "total").state) == pytest.approx(0.335775)


async def test_rates_file(hass: HomeAssistant, serve, make_entry) -> None:
    """A newer rates file is used; an older or broken one is not."""
    rates = rates_file()
    rates["updated"] = "2026-12-30"
    rates["vat"][-1] = {"from": "2026-05-01", "to": None, "rate": "0.19"}
    serve(rates=json.dumps(rates))
    await setup(hass, make_entry())
    assert float(value(hass, "vat").state) == 19
    old_vat = {"vat": rates_file()["vat"]}
    for bad in (
        json.dumps({**rates, **old_vat, "updated": "2020-01-01"}),
        json.dumps({**rates, **old_vat, "updated": "2036-04-01"}),
        "oops",
    ):
        serve(rates=bad)
        await press(hass)
        assert float(value(hass, "vat").state) == 19


async def test_expired_vat_warns(
    hass: HomeAssistant, serve, make_entry, freezer
) -> None:
    """After the known end date the last VAT is kept, with a warning."""
    entry = make_entry()
    await setup(hass, entry)
    assert not ir.async_get(hass).async_get_issue(DOMAIN, "rates_expired")
    freezer.move_to("2027-04-01T10:00:00+00:00")
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert float(value(hass, "vat").state) == 5
    assert ir.async_get(hass).async_get_issue(DOMAIN, "rates_expired")


async def test_unload_and_remove(
    hass: HomeAssistant, serve, make_entry, hass_storage
) -> None:
    """Nothing is left behind."""
    entry = make_entry()
    await setup(hass, entry)
    assert DOMAIN in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert DOMAIN not in hass_storage


def test_rates_url_points_at_the_shipped_file() -> None:
    """The online file and the shipped copy are the same file."""
    assert (ROOT / RATES_URL.split("/main/")[1]).is_file()
