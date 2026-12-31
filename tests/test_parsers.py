"""Tests for the page readers."""

import copy
from datetime import date
import re

import pytest

from custom_components.eac_tariffs.parsers import (
    ParseError,
    merge_fuel,
    parse_fuel,
    parse_number,
    parse_pso,
    parse_rates_file,
    parse_tariffs,
)

from .helpers import page, rates_file

TODAY = date(2026, 12, 29)

MONTH_NAMES = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]


def fuel_page(rows: list[tuple[str, str, str]]) -> str:
    """Build a small fuel page from (month, total, revised) rows."""
    head = page("fuel_price_adjustment")
    head = head[head.index("<table") : head.index("<tbody>") + 7]
    body = ""
    for month, total, revised in rows:
        for i, level in enumerate(("HIGH", "MEDIUM", "LOW")):
            low = level == "LOW"
            months = (
                f'<td rowspan="3">-</td><td rowspan="3">{month}</td>'
                '<td rowspan="3">700,00</td>'
                if i == 0
                else ""
            )
            body += (
                f"<tr><td>{level}</td><td>0,0002</td>{months}<td>{level}</td>"
                f"<td>{total if low else '9,9'}</td><td></td><td></td><td></td>"
                f"<td>{revised if low else '8,8'}</td></tr>"
            )
    return f"{head}{body}</tbody></table>"


def test_fuel_fixture() -> None:
    """Homes use low voltage, the bimonthly label and the revised price."""
    fuel = parse_fuel(page("fuel_price_adjustment"), TODAY)
    assert fuel["2026-12"] == "0.096314"
    assert fuel["2026-03"] == "0.080159"
    assert fuel["2026-01"] == "0.099308"
    assert len(fuel) == 12
    assert "2027-01" not in fuel  # present on the page, but blank


def test_fuel_fixture_read_in_january() -> None:
    """The blank January row does not hide December."""
    fuel = parse_fuel(page("fuel_price_adjustment"), date(2027, 1, 5))
    assert max(fuel) == "2026-12"


def test_fuel_negative_zero_and_blank_revised() -> None:
    """Negative and zero are prices; a blank revised price falls back to total."""
    fuel = parse_fuel(
        fuel_page(
            [
                ("October", "1,0000", "0"),
                ("November", "-1,2345", ""),
                ("December", "2,0000", "\u22120,5000"),
            ]
        ),
        TODAY,
    )
    assert fuel == {"2026-10": "0", "2026-11": "-0.012345", "2026-12": "-0.005"}


@pytest.mark.parametrize(
    ("today", "months", "last"),
    [
        (date(2027, 1, 20), ["January"], "2027-01"),
        (date(2026, 12, 30), ["January"], "2027-01"),  # published early
        (date(2027, 1, 2), MONTH_NAMES, "2026-12"),  # last year's table
        (date(2027, 2, 2), ["November", "December", "January"], "2027-01"),
    ],
)
def test_fuel_years(today: date, months: list[str], last: str) -> None:
    """Years are worked out when the page does not give them."""
    assert max(parse_fuel(fuel_page([(m, "1", "1") for m in months]), today)) == last


@pytest.mark.parametrize(
    "rows",
    [
        [("December", "963,14", "963,14")],
        [("December", "abc", "abc")],
        [("Decembre", "1", "1")],
        [("October", "1", "1"), ("December", "1", "1")],
        [("November 2025", "1", "1"), ("December 2026", "1", "1")],
        [],
    ],
)
def test_fuel_rejects(rows: list[tuple[str, str, str]]) -> None:
    """Anything odd is rejected, never guessed."""
    with pytest.raises(ParseError):
        parse_fuel(fuel_page(rows), TODAY)


def test_fuel_new_table_keeps_the_price_in_force() -> None:
    """A new year's table can be blank, or hold only the month to come."""
    known = {"2026-12": "0.096314"}
    january = date(2027, 1, 5)
    for rows in (
        [("January", "", ""), ("February", "", "")],
        [("January 2027", "", ""), ("February 2027", "", "")],
    ):
        new = parse_fuel(fuel_page(rows), january)
        assert new == {}
        assert merge_fuel(known, new, january) == known

    early = parse_fuel(fuel_page([("January", "5", "4")]), date(2026, 12, 30))
    assert merge_fuel(known, early, date(2026, 12, 30)) == {**known, "2027-01": "0.04"}

    # A corrected price replaces the old one.
    assert merge_fuel(known, {"2026-12": "0.09"}, january) == {"2026-12": "0.09"}


@pytest.mark.parametrize(
    ("known", "new"),
    [({}, {}), ({"2026-09": "0.1"}, {}), ({}, {"2027-01": "0.1"})],
)
def test_fuel_too_old_or_missing(known: dict, new: dict) -> None:
    """Without a recent price the source counts as failed."""
    with pytest.raises(ParseError, match="no recent"):
        merge_fuel(known, new, TODAY)


@pytest.mark.parametrize("span", ["\u00b2", "abc", "-1", "0", "", "9" * 5000])
def test_odd_spans(span: str) -> None:
    """A strange rowspan or colspan does not crash the reader."""
    html = page("public_service_obligations")
    html += f'<table><tr><td colspan="{span}">x</td></tr></table>'
    assert parse_pso(html)


def test_tariffs_fixture() -> None:
    """Both tariffs are read and the old example fuel figure is ignored."""
    tariffs = parse_tariffs(page("kwh_price_calculation"))
    assert tariffs == {
        "01": {
            "standard": {
                "generation": "0.1789",
                "network": "0.0393",
                "ancillary": "0",
            },
            "meter_reading": "0.94",
            "supply": "8",
        },
        "02": {
            "standard": {
                "generation": "0.1794",
                "network": "0.0393",
                "ancillary": "0",
            },
            "economy": {
                "generation": "0.1786",
                "network": "0.0393",
                "ancillary": "0",
            },
            "meter_reading": "0.94",
            "supply": "8",
        },
    }
    assert "0.026695" not in str(tariffs)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("17,89", "1789"),
        ("17,89", ""),
        ("Network Charge", "Other"),
        ("Code 02", "Code 08"),
        ("Basic Price", "Price"),
        ("Economy", "Night"),
    ],
)
def test_tariffs_reject(old: str, new: str) -> None:
    """A changed tariff page is rejected."""
    html = re.sub(
        old.replace(" ", r"\s*(?:<br\s*/?>)?\s*"), new, page("kwh_price_calculation")
    )
    assert html != page("kwh_price_calculation")
    with pytest.raises(ParseError):
        parse_tariffs(html)


def test_pso_fixture() -> None:
    """Old rate, new rate and start date."""
    assert parse_pso(page("public_service_obligations")) == [
        {"from": None, "rate": "0.00051"},
        {"from": "2027-01-01", "rate": "0.00065"},
    ]


@pytest.mark.parametrize(
    "text",
    [
        "The charge is 0,00065/kWh",
        "from €0,051/kWh to €0,065/kWh from 01/01/2027",
        "from €0,00051/kWh to €0,00065/kWh from 31/02/2027",
        "",
    ],
)
def test_pso_rejects(text: str) -> None:
    """A sentence that is missing or makes no sense is rejected."""
    with pytest.raises(ParseError):
        parse_pso(f"<p>{text}</p>")


def test_rates_file() -> None:
    """The shipped file is valid and bad edits are caught."""
    good = rates_file()
    assert parse_rates_file(good, date.today())["vat"][-1] == {
        "from": "2026-05-01",
        "to": "2027-03-31",
        "rate": "0.05",
    }
    for change in (
        {"vat": []},
        {"vat": [{"from": "2026-05-01", "to": None, "rate": 5}]},
        {"vat": [{"from": "2026-05-01", "to": None, "rate": "x"}]},
        {"vat": [good["vat"][1], good["vat"][0]]},
        {"res_fund": None},
        {"updated": "soon"},
        {"updated": "2036-04-01"},
    ):
        with pytest.raises(ParseError):
            parse_rates_file({**copy.deepcopy(good), **change}, TODAY)
    with pytest.raises(ParseError):
        parse_rates_file([], TODAY)


def test_parse_number() -> None:
    """Blank is not zero."""
    assert parse_number(" \u200b") is None
    assert parse_number("0") == 0
    assert str(parse_number("-1,5")) == "-1.5"
