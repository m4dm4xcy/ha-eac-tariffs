"""Tests of the settings screens."""

import json

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest

from custom_components.eac_tariffs.const import DOMAIN

from .conftest import EXPORT, IMPORT
from .helpers import ROOT


@pytest.fixture(autouse=True)
def _meters(hass: HomeAssistant) -> None:
    for entity_id in (IMPORT, EXPORT):
        hass.states.async_set(
            entity_id,
            "5",
            {
                "device_class": "energy",
                "state_class": "total_increasing",
                "unit_of_measurement": "kWh",
            },
        )
    hass.states.async_set("sensor.today", "5", {"device_class": "energy"})


BILL = {
    "tariff": "01",
    "import_sensor": IMPORT,
    "export_sensor": EXPORT,
    "billing_start": "2026-11-15",
    "starting_credit": 500,
}


async def test_set_up_and_change(hass: HomeAssistant, serve) -> None:
    """Set up prices only, then add the bill, then remove it again."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"tariff": "01"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    entry = result["result"]
    assert entry.runtime_data.usage is None

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], BILL)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options == BILL
    assert entry.runtime_data.usage

    result = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(
        result["flow_id"], {"tariff": "02"}
    )
    await hass.async_block_till_done()
    assert entry.runtime_data.usage is None


@pytest.mark.parametrize(
    ("change", "field", "error"),
    [
        ({"import_sensor": None}, "import_sensor", "import_needed"),
        ({"import_sensor": "sensor.today"}, "import_sensor", "not_a_meter"),
        ({"export_sensor": IMPORT}, "export_sensor", "same_sensor"),
        ({"tariff": "02"}, "import_sensor", "bill_needs_tariff_01"),
        ({"billing_start": None}, "billing_start", "start_needed"),
        ({"billing_start": "2027-01-15"}, "billing_start", "start_in_future"),
    ],
)
async def test_mistakes(hass: HomeAssistant, serve, change, field, error) -> None:
    """Mistakes are explained, and can be corrected."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    data = {k: v for k, v in {**BILL, **change}.items() if v is not None}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], data)
    assert result["errors"] == {field: error}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], BILL)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


def test_texts_match() -> None:
    """English and Greek have the same texts and placeholders."""

    def shape(node):
        if isinstance(node, dict):
            return {key: shape(child) for key, child in node.items()}
        return sorted(part.split("}")[0] for part in node.split("{")[1:])

    folder = ROOT / "custom_components" / DOMAIN / "translations"
    english, greek = (
        json.loads((folder / f"{language}.json").read_text(encoding="utf-8"))
        for language in ("en", "el")
    )
    assert shape(english) == shape(greek)
