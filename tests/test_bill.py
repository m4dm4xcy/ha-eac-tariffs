"""Tests for the bill, with invented usage and results worked out by hand."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal as D

import pytest

from custom_components.eac_tariffs.bill import calculate_bill, expected_end
from custom_components.eac_tariffs.parsers import (
    parse_fuel,
    parse_pso,
    parse_rates_file,
    parse_tariffs,
)
from custom_components.eac_tariffs.prices import Prices, period_at, prices_on

from .helpers import page, rates_file

SOURCES = {
    "fuel": parse_fuel(page("fuel_price_adjustment"), date(2026, 12, 29)),
    "tariffs": parse_tariffs(page("kwh_price_calculation")),
    "pso": parse_pso(page("public_service_obligations")),
    "rates": parse_rates_file(rates_file(), date.max),
}
# The first bill is from before the tariff changed.
OLD_TARIFF = {
    "generation": D("0.1034"),
    "network": D("0.0366"),
    "ancillary": D("0.0065"),
    "meter_reading": D("0.96"),
    "supply": D("6.88"),
}


def prices(day: date, **changes: D) -> Prices:
    """Return tariff 01 prices on a day."""
    return replace(prices_on(SOURCES, "01", day), **changes)


@pytest.mark.parametrize(
    ("issued", "changes", "one_off", "used", "expected"),
    [
        # 42.19 + 32.70 + 26.10 + 4.63 + 0.36 + 0.96 + 6.88 + 0.91; VAT 10.33
        (
            date(2026, 3, 15),
            OLD_TARIFF,
            "0.91",
            (713, 305, 0),
            (408, 0, "114.73", "2.04", "127.10"),
        ),
        # 23.74 + 0.31 + 8.94; VAT 1.65
        (date(2026, 5, 15), {}, 0, (604, 1015, 0), (0, 411, "32.99", 0, "34.64")),
        # 11.67 + 0.15 + 8.94; VAT 1.04
        (date(2026, 7, 15), {}, 0, (297, 455, 411), (0, 569, "20.76", 0, "21.80")),
        # 36.08 + 0.47 + 8.94; VAT 2.27
        (date(2026, 9, 15), {}, 0, (918, 431, 569), (0, 82, "45.49", 0, "47.76")),
        # 40.07 + 21.57 + 20.55 + 0.27 + 8.94; VAT 4.57
        (
            date(2026, 12, 15),
            {},
            0,
            (523, 217, 82),
            (224, 0, "91.40", "1.12", "97.09"),
        ),
    ],
)
def test_bills_in_a_row(issued, changes, one_off, used, expected) -> None:
    """Five bills, each starting with the credit left by the one before."""
    bill = calculate_bill(
        prices(issued, **changes),
        imported=D(used[0]),
        exported=D(used[1]),
        credit_in=D(used[2]),
        one_off=D(one_off),
    )
    assert (
        bill.net,
        bill.credit_out,
        bill.before_vat,
        bill.res_fund,
        bill.total,
    ) == tuple(D(value) for value in expected)


def test_first_bill_uses_its_own_fuel_and_vat() -> None:
    """The issue month decides the fuel price; VAT was 9% then."""
    march = prices(date(2026, 3, 15))
    assert (march.fuel, march.fuel_month, march.vat) == (
        D("0.080159"),
        "2026-03",
        D("0.09"),
    )


def test_total_per_kwh() -> None:
    """Matches the total worked out by hand."""
    assert round(prices(date(2026, 12, 29)).total, 6) == D("0.335775")


def test_negative_fuel() -> None:
    """Negative fuel lowers the bill."""
    bill = calculate_bill(prices(date(2026, 12, 29), fuel=D("-0.01")), imported=D(100))
    assert bill.lines["fuel"] == D("-1.00")
    # 17.89 - 1.00 + 3.93 + 0 + 0.05 + 0.94 + 8.00 = 29.81; VAT 1.49; RES 0.50
    assert (bill.before_vat, bill.total) == (D("29.81"), D("31.80"))


def test_ancillary_returns() -> None:
    """The ancillary charge applies to all import, covered or not."""
    bill = calculate_bill(
        prices(date(2026, 12, 29), ancillary=D("0.0065")),
        imported=D(200),
        exported=D(500),
    )
    assert bill.net == 0
    assert bill.lines["ancillary"] == D("1.30")
    # 7.86 + 1.30 + 0.10 + 8.94 = 18.20; VAT 0.91
    assert bill.total == D("19.11")


def test_credit_runs_out() -> None:
    """Only the part beyond the credit pays for energy."""
    bill = calculate_bill(
        prices(date(2026, 12, 29)),
        imported=D(500),
        exported=D(100),
        credit_in=D(300),
    )
    assert (bill.net, bill.credit_out) == (100, 0)
    # 17.89 + 9.63 + 19.65 + 0.26 + 8.94 = 56.37; VAT 2.82; RES 0.50
    assert (bill.before_vat, bill.total) == (D("56.37"), D("59.69"))
    exact = calculate_bill(
        prices(date(2026, 12, 29)),
        imported=D(400),
        exported=D(100),
        credit_in=D(300),
    )
    assert (exact.net, exact.credit_out) == (0, 0)


def test_public_service_change() -> None:
    """New rate from 1 January 2027; a bill started earlier keeps the old one."""
    assert prices(date(2026, 12, 31)).pso == D("0.00051")
    assert prices(date(2027, 1, 1)).pso == D("0.00065")
    spanning = prices_on(SOURCES, "01", date(2027, 1, 20), pso_day=date(2026, 11, 20))
    assert spanning.pso == D("0.00051")
    bill = calculate_bill(prices(date(2027, 1, 1)), imported=D(1000))
    assert bill.lines["public_service"] == D("0.65")


def test_unpublished_month_uses_the_latest_known() -> None:
    """January's fuel price is still blank, so December's is used and named."""
    january = prices(date(2027, 1, 10))
    assert (january.fuel, january.fuel_month) == (D("0.096314"), "2026-12")


def test_clock_before_the_first_fuel_month() -> None:
    """A clock that is behind gives the oldest price, not a crash."""
    sources = {**SOURCES, "fuel": {"2027-01": "0.09", "2027-02": "0.08"}}
    assert prices_on(sources, "01", date(2026, 12, 31)).fuel == D("0.09")


def test_vat_after_its_end_date_is_flagged() -> None:
    """The last rate is kept, not guessed, and marked as unconfirmed."""
    assert prices(date(2027, 3, 31)).vat_confirmed
    april = prices(date(2027, 4, 1))
    assert april.vat == D("0.05")
    assert not april.vat_confirmed
    assert april.res_fund_confirmed


def test_two_rate_tariff() -> None:
    """Tariff 02 depends on the time of day."""
    day = date(2026, 12, 29)
    standard = prices_on(SOURCES, "02", day, period="standard")
    economy = prices_on(SOURCES, "02", day, period="economy")
    assert (standard.generation, economy.generation) == (D("0.1794"), D("0.1786"))
    assert [
        period_at(datetime(2026, 12, 29, hour, minute))
        for hour, minute in ((8, 59), (9, 0), (22, 59), (23, 0))
    ] == ["economy", "standard", "standard", "economy"]


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (date(2026, 11, 15), date(2027, 1, 15)),
        (date(2026, 10, 31), date(2026, 12, 31)),
        (date(2026, 12, 31), date(2027, 2, 28)),
        (date(2027, 12, 31), date(2028, 2, 29)),
    ],
)
def test_expected_end(start, end) -> None:
    """Two months later, also over the new year and into a shorter month."""
    assert expected_end(start) == end
