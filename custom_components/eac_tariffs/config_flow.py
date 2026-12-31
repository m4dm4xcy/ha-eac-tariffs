"""Settings screens."""

from __future__ import annotations

from datetime import date
from typing import Any

from homeassistant.components.sensor import (
    ATTR_STATE_CLASS,
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.selector import (
    DateSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
)
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .const import (
    CONF_BILLING_START,
    CONF_EXPORT_SENSOR,
    CONF_IMPORT_SENSOR,
    CONF_STARTING_CREDIT,
    CONF_TARIFF,
    DOMAIN,
)
from .prices import TARIFF_SINGLE, TARIFF_TWO_RATE

_ENERGY_SENSOR = EntitySelector(
    EntitySelectorConfig(
        filter={"domain": SENSOR_DOMAIN, "device_class": SensorDeviceClass.ENERGY}
    )
)

SCHEMA = vol.Schema(
    {
        vol.Required(CONF_TARIFF, default=TARIFF_SINGLE): SelectSelector(
            SelectSelectorConfig(
                options=[TARIFF_SINGLE, TARIFF_TWO_RATE], translation_key=CONF_TARIFF
            )
        ),
        vol.Optional(CONF_IMPORT_SENSOR): _ENERGY_SENSOR,
        vol.Optional(CONF_EXPORT_SENSOR): _ENERGY_SENSOR,
        vol.Optional(CONF_BILLING_START): DateSelector(),
        vol.Optional(CONF_STARTING_CREDIT, default=0): NumberSelector(
            NumberSelectorConfig(
                min=0,
                max=1000000,
                step=1,
                mode=NumberSelectorMode.BOX,
                unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
            )
        ),
    }
)


@callback
def _find_errors(hass: HomeAssistant, user_input: dict[str, Any]) -> dict[str, str]:
    errors: dict[str, str] = {}
    import_sensor = user_input.get(CONF_IMPORT_SENSOR)
    export_sensor = user_input.get(CONF_EXPORT_SENSOR)
    start = user_input.get(CONF_BILLING_START)

    for key in (CONF_IMPORT_SENSOR, CONF_EXPORT_SENSOR):
        state = hass.states.get(user_input[key]) if user_input.get(key) else None
        if user_input.get(key) and (
            state is None
            or state.attributes.get(ATTR_STATE_CLASS)
            not in (SensorStateClass.TOTAL, SensorStateClass.TOTAL_INCREASING)
        ):
            errors[key] = "not_a_meter"
    if export_sensor and not import_sensor:
        errors[CONF_IMPORT_SENSOR] = "import_needed"
    if export_sensor and export_sensor == import_sensor:
        errors[CONF_EXPORT_SENSOR] = "same_sensor"
    if import_sensor and user_input[CONF_TARIFF] != TARIFF_SINGLE:
        errors[CONF_IMPORT_SENSOR] = "bill_needs_tariff_01"
    if import_sensor and not start:
        errors[CONF_BILLING_START] = "start_needed"
    if start and date.fromisoformat(start) > dt_util.now().date():
        errors[CONF_BILLING_START] = "start_in_future"
    return errors


class EacConfigFlow(ConfigFlow, domain=DOMAIN):
    """First set-up."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the settings."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _find_errors(self.hass, user_input)
            if not errors:
                return self.async_create_entry(title="EAC", data={}, options=user_input)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(SCHEMA, user_input),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> EacOptionsFlow:
        """Return the screen for changing the settings later."""
        return EacOptionsFlow()


class EacOptionsFlow(OptionsFlowWithReload):
    """Change the settings, for example when a new bill arrives."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the settings."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _find_errors(self.hass, user_input)
            if not errors:
                return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                SCHEMA, user_input or self.config_entry.options
            ),
            errors=errors,
        )
