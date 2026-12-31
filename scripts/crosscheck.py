"""Weekly check of our prices against other sources. For the project owner only.

Run from the repository root: python -m scripts.crosscheck
Exits with an error when something needs a look; GitHub then emails the owner.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
import html
import io
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from pypdf import PdfReader

from custom_components.eac_tariffs.const import SOURCE_URLS
from custom_components.eac_tariffs.parsers import (
    MONTHS,
    merge_fuel,
    parse_fuel,
    parse_pso,
    parse_rates_file,
    parse_tariffs,
)
from custom_components.eac_tariffs.prices import prices_on

RATES = Path("custom_components/eac_tariffs/rates.json")
APPLIANCES = (
    "https://www.eac.com.cy/en/supply/for-the-house/energy-calculator-saving-tips/"
)
CALCULATOR = "https://electricity-calculator.cy/api/getCurrentRate"
TEDB = "https://ec.europa.eu/taxation_customs/tedb/ws/"
# The EU service says 9% while real bills charge 5%, so it is only watched for
# changes. After checking a change, put the new figure here.
TEDB_LAST_SEEN = Decimal(9)
TEDB_REQUEST = """<soapenv:Envelope
 xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/"
 xmlns:m="urn:ec.europa.eu:taxud:tedb:services:v1:IVatRetrievalService"
 xmlns:t="urn:ec.europa.eu:taxud:tedb:services:v1:IVatRetrievalService:types">
<soapenv:Body><m:retrieveVatRatesReqMsg>
<t:memberStates><t:isoCode>CY</t:isoCode></t:memberStates>
<t:situationOn>{day}</t:situationOn>
</m:retrieveVatRatesReqMsg></soapenv:Body></soapenv:Envelope>"""


def fetch(url: str, data: bytes | None = None, **headers: str) -> bytes:
    """Read a URL, trying three times."""
    url = urllib.parse.quote(url, safe=":/?&=%")
    headers = {"User-Agent": "ha-eac-tariffs-crosscheck", **headers}
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, data, headers)
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read()
        except urllib.error.URLError, TimeoutError:
            if attempt == 2:
                raise
            time.sleep(5)
    raise AssertionError


def check_calculator(sources: dict, today: date) -> list[str]:
    """Compare every charge. Charges that are zero or negative are left out there."""
    theirs = json.loads(fetch(CALCULATOR), parse_float=Decimal)
    ours = prices_on(sources, "01", today)
    pairs = {
        "generation": ("electricityGeneration", ours.generation),
        "network": ("networkUsage", ours.network),
        "ancillary": ("ancillaryServices", ours.ancillary),
        "fuel": ("fuelAdjustment", ours.fuel),
        "public service": ("publicServiceObligation", ours.pso),
        "RES fund": ("resEsFund", ours.res_fund),
    }
    problems = []
    for name, (key, mine) in pairs.items():
        other = Decimal(theirs["breakdown"].get(key, 0))
        if other == 0 and mine <= 0:
            continue
        if abs(other - mine) > Decimal("0.000001"):
            problems.append(f"calculator site: {name} is {other}, ours is {mine}")
    if not problems and abs(Decimal(theirs["total"]) - ours.total) > Decimal("0.0001"):
        problems.append(
            f"calculator site: total is {theirs['total']}, ours is {ours.total}"
        )
    return problems


def read_footnote(text: str) -> tuple[date, dict[str, Decimal]]:
    """Return the first day of the last month covered, and the rates."""
    text = " ".join(text.split())
    period = re.search(
        r"for the months? of ([A-Za-z]+)(?: and ([A-Za-z]+))? (\d{4})", text
    )
    patterns = {
        "vat": r"VAT \((\d+(?:[.,]\d+)?)\s*%\)",
        "res_fund": r"Renewable Energy Sources \((\d+[.,]\d+) cent",
        "pso": r"PSO charge \((\d+[.,]\d+) cent",
    }
    found = {name: re.search(pattern, text) for name, pattern in patterns.items()}
    if not period or not all(found.values()):
        raise ValueError("footnote not found")
    month = MONTHS.index((period[2] or period[1]).lower()) + 1
    return date(int(period[3]), month, 1), {
        name: Decimal(match[1].replace(",", ".")) / 100
        for name, match in found.items()
        if match
    }


def check_appliances(sources: dict, today: date) -> list[str]:
    """Compare VAT, RES fund and public service with EAC's appliance sheet."""
    page = html.unescape(fetch(APPLIANCES).decode("utf-8"))
    links = {
        link
        for link in re.findall(r"""["']([^"'<>]+\.pdf)["']""", page.replace("\\/", "/"))
        if re.search(r"/ENG-[^/]*20\d\d\.pdf$", link)
    }
    if len(links) != 1:
        return [f"appliance sheet: expected one link, found {len(links)}"]
    reader = PdfReader(io.BytesIO(fetch(urllib.parse.urljoin(APPLIANCES, links.pop()))))
    month, theirs = read_footnote("\n".join(p.extract_text() for p in reader.pages))
    fuel = {**sources["fuel"], "0000-00": "0"}  # not compared here
    ours = prices_on({**sources, "fuel": fuel}, "01", month)
    print(f"  the sheet is for {month:%B %Y}")
    return [
        f"appliance sheet ({month:%B %Y}): {name} is {value}, ours is {getattr(ours, name)}"
        for name, value in theirs.items()
        if value != getattr(ours, name)
    ]


def check_eu_vat(sources: dict, today: date) -> list[str]:
    """Notice a change in the EU VAT service."""
    action = (
        "urn:ec.europa.eu:taxud:tedb:services:v1:VatRetrievalService/RetrieveVatRates"
    )
    answer = fetch(
        TEDB,
        TEDB_REQUEST.format(day=today).encode(),
        **{"Content-Type": "text/xml", "SOAPAction": f'"{action}"'},
    ).decode("utf-8")
    rates = {
        Decimal(value[1]).normalize()
        for block in answer.split("<vatRateResults>")
        if "electricity for domestic use" in block.lower()
        and (value := re.search(r"<value>(\d+(?:\.\d+)?)</value>", block))
    }
    if rates != {TEDB_LAST_SEEN}:
        shown = ", ".join(map(str, sorted(rates))) or "nothing"
        return [f"EU VAT service: now says {shown}, was {TEDB_LAST_SEEN}%"]
    return []


def check_end_dates(sources: dict, today: date) -> list[str]:
    """Warn a month before a rate in our own file runs out."""
    return [
        f"rates file: {name} ends on {last['to']}; add what comes next"
        for name in ("vat", "res_fund")
        if (last := sources["rates"][name][-1])["to"]
        and date.fromisoformat(last["to"]) < today + timedelta(days=30)
    ]


def main() -> int:
    """Run all checks."""
    today = datetime.now(UTC).date()
    readers: dict[str, Callable] = {
        "fuel": lambda text: merge_fuel({}, parse_fuel(text, today), today),
        "tariffs": parse_tariffs,
        "pso": parse_pso,
    }
    sources = {"rates": parse_rates_file(json.loads(RATES.read_text("utf-8")), today)}
    problems = []
    for name, reader in readers.items():
        try:
            sources[name] = reader(fetch(SOURCE_URLS[name]).decode("utf-8"))
        except (OSError, ValueError) as err:
            problems.append(f"EAC page {name}: {err}")
    if problems:
        print("The other checks need all EAC pages, so they were skipped.")
    else:
        prices = prices_on(sources, "01", today)
        print(f"EAC pages read. Tariff 01 total: {prices.total:.6f} EUR/kWh")
        print(f"  {prices}")
        for check in (
            check_calculator,
            check_appliances,
            check_eu_vat,
            check_end_dates,
        ):
            print(check.__name__)
            try:
                problems += check(sources, today)
            except (OSError, ValueError, KeyError, TypeError) as err:
                problems.append(f"{check.__name__} could not run: {err!r}")

    report = "\n".join(f"- {p}" for p in problems) or "All sources agree."
    print(f"\n{report}")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        Path(summary).write_text(f"## Price cross-check\n\n{report}\n", "utf-8")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
