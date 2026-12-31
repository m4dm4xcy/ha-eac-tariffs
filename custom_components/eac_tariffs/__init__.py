"""EAC tariffs: electricity prices and bill for Cyprus."""

from __future__ import annotations

from datetime import datetime

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_change

from .const import CONF_IMPORT_SENSOR, DOMAIN
from .coordinator import (
    EacConfigEntry,
    EacData,
    PriceCoordinator,
    UsageCoordinator,
    price_store,
)

PLATFORMS = [Platform.BUTTON, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: EacConfigEntry) -> bool:
    """Set up from a config entry."""
    prices = PriceCoordinator(hass, entry)
    if not await prices.async_load():
        await prices.async_config_entry_first_refresh()

    usage = None
    if entry.options.get(CONF_IMPORT_SENSOR):
        usage = UsageCoordinator(hass, entry)
        # Prices must keep working when there is no meter history yet.
        await usage.async_refresh()
    entry.runtime_data = EacData(prices, usage)

    @callback
    def _new_period(_: datetime) -> None:
        prices.async_update_listeners()

    # Prices can change at midnight; tariff 02 changes at 09:00 and 23:00.
    entry.async_on_unload(
        async_track_time_change(hass, _new_period, hour=[0, 9, 23], minute=0, second=0)
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EacConfigEntry) -> bool:
    """Unload a config entry."""
    _delete_issues(hass)
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: EacConfigEntry) -> None:
    """Forget the stored prices when the integration is removed."""
    await price_store(hass).async_remove()


@callback
def _delete_issues(hass: HomeAssistant) -> None:
    for domain, issue_id in list(ir.async_get(hass).issues):
        if domain == DOMAIN:
            ir.async_delete_issue(hass, domain, issue_id)
