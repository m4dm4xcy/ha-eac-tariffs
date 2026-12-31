"""Button to read the prices now."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import DOMAIN, SOURCE_NAMES
from .coordinator import EacConfigEntry, PriceCoordinator
from .entity import EacEntity

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: EacConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the button."""
    async_add_entities([RefreshButton(entry.runtime_data.prices, entry, "refresh")])


class RefreshButton(EacEntity[PriceCoordinator], ButtonEntity):
    """Read all prices, and the meters if there is a bill."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        """Stay usable when the last update failed."""
        return True

    async def async_press(self) -> None:
        """Refresh now."""
        await self.coordinator.async_refresh()
        if usage := self._entry.runtime_data.usage:
            await usage.async_refresh()
        if self.coordinator.failed:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="refresh_failed",
                translation_placeholders={
                    "sources": ", ".join(
                        SOURCE_NAMES[s] for s in sorted(self.coordinator.failed)
                    )
                },
            )
