"""Constants for EAC tariffs."""

from datetime import timedelta
import logging

DOMAIN = "eac_tariffs"
LOGGER = logging.getLogger(__package__)

CONF_TARIFF = "tariff"
CONF_IMPORT_SENSOR = "import_sensor"
CONF_EXPORT_SENSOR = "export_sensor"
CONF_BILLING_START = "billing_start"
CONF_STARTING_CREDIT = "starting_credit"

_EAC = "https://www.eac.com.cy/en/supply/for-the-house/electricity-tariffs"
SOURCE_URLS = {
    "fuel": f"{_EAC}/fuel-price-adjustment/",
    "tariffs": f"{_EAC}/kwh-price-calculation/",
    "pso": f"{_EAC}/ypochreoseis-paroches-demosias-yperesias-y-p-d-y/",
}
SOURCE_NAMES = {
    "fuel": "Fuel price adjustment",
    "tariffs": "kWh price calculation",
    "pso": "Public Service Obligations",
}
# VAT and RES fund rates, edited by the project owner. The copy shipped with
# the integration is used whenever this one cannot be read.
RATES_URL = (
    "https://raw.githubusercontent.com/m4dm4xcy/ha-eac-tariffs/main/"
    "custom_components/eac_tariffs/rates.json"
)

UPDATE_EVERY = timedelta(hours=24)
RETRY_EVERY = timedelta(hours=2)
SETUP_RETRY_EVERY = timedelta(minutes=30)
WARN_AFTER = timedelta(days=3)
# The pages are about 0.2 MB. Anything much larger is not a real page.
MAX_PAGE_BYTES = 5_000_000
BILL_UPDATE_EVERY = timedelta(minutes=10)
