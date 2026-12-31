# EAC Tariffs for Home Assistant

Electricity prices for homes in Cyprus, read from the website of the Electricity Authority of Cyprus (EAC), and your bill so far, including net metering. No EAC login is needed, and your meter readings never leave your home.

> **Early version.** The bill formula matches five real bills to the cent, but the integration has not yet run beside a real meter for a full billing period. This is not an EAC product, and EAC has no part in it.

## What you get

**Prices**, for tariff 01 (single rate) and 02 (two rates):

- total price per kWh, ready for the Energy dashboard
- each charge: generation, fuel adjustment, network, ancillary services, public service obligations, RES fund, VAT, meter reading and supply
- for tariff 02, the standard (09:00-23:00) and economy (23:00-09:00) totals; the other sensors follow the clock

**Your bill so far**, for tariff 01, if you choose your meter sensors:

- what the bill would be if it was issued today, with every line shown as an attribute
- the solar credit you have left
- import and export since the billing start
- days left until the bill is expected, counted as two months from the billing start (EAC may read the meter a few days either side)

A button reads the prices again straight away. Texts are in English and Greek.

## Install

You need Home Assistant 2026.12 or newer.

1. In HACS, open the menu at the top right, choose **Custom repositories**, add `https://github.com/m4dm4xcy/ha-eac-tariffs` as type **Integration**, and download it.
   Without HACS: copy `custom_components/eac_tariffs` into the `custom_components` folder of your Home Assistant.
2. Restart Home Assistant.
3. Go to **Settings > Devices & services > Add integration** and search for **EAC Tariffs**.

## Settings

| Setting | What to enter |
|---|---|
| Tariff | 01 or 02 |
| Grid import sensor | Total energy taken from the grid. Leave empty for prices only |
| Grid export sensor | Total energy sent to the grid. Leave empty without solar |
| Billing start date | The last day of your previous bill |
| Starting credit | Unused kWh carried over, as shown on your previous bill |

**When a new bill arrives**, open the integration's settings and enter the new start date and credit.

The import and export are read from Home Assistant's own long-term history, so the start date can be in the past, as long as the sensors existed then. If they did not, you get a warning that the bill may be too low.

## Good to know

- **Fuel price:** EAC uses the price of the month in which the bill is issued. Until the new month is published, the latest known month is used; the `fuel_month` attribute says which.
- **Public service charge:** a newly announced rate applies to the bill if your billing period starts on or after its date. That is how EAC words it, but no real bill has confirmed it yet. The difference is a few cents.
- **Total price** is for a kWh that solar credit does not cover.
- **One-off charges** by the regulator are not published anywhere readable, so they are not included.
- **Not included yet:** tariff 08, and the bill for tariff 02, because there was no real bill to check them against.

## Where the prices come from

Each Home Assistant reads three EAC pages about once a day, at a different time for every home: [fuel adjustment](https://www.eac.com.cy/en/supply/for-the-house/electricity-tariffs/fuel-price-adjustment/), [tariff charges](https://www.eac.com.cy/en/supply/for-the-house/electricity-tariffs/kwh-price-calculation/) and [public service obligations](https://www.eac.com.cy/en/supply/for-the-house/electricity-tariffs/ypochreoseis-paroches-demosias-yperesias-y-p-d-y/). VAT and the RES fund come from [a small file](custom_components/eac_tariffs/rates.json) in this repository.

If a page cannot be read or looks wrong, the last good prices are kept, it tries again every couple of hours, and after three days a warning appears under **Settings > Repairs**. Prices are never guessed.

## Problems

[Open an issue](https://github.com/m4dm4xcy/ha-eac-tariffs/issues). Please leave out your name, address and account number.

To remove the integration, delete it under **Settings > Devices & services**; its stored prices are deleted too.

## Licence

[MIT](LICENSE)
