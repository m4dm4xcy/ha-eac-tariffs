"""Tests of the owner's weekly check."""

from datetime import date
from decimal import Decimal

import pytest

from custom_components.eac_tariffs.parsers import parse_rates_file
from scripts.crosscheck import check_end_dates, read_footnote

from .helpers import rates_file


def test_footnote() -> None:
    """The appliance sheet gives its last month and three rates."""
    text = """(31,28 cent/kWh) price of Domestic Customers for the months of July
    and August 2026, including VAT (5%), the charge for Renewable Energy Sources
    (0,5 cent/kWh), as well as the PSO charge (0,051 cent/kWh)."""
    assert read_footnote(text) == (
        date(2026, 8, 1),
        {
            "vat": Decimal("0.05"),
            "res_fund": Decimal("0.005"),
            "pso": Decimal("0.00051"),
        },
    )
    with pytest.raises(ValueError):
        read_footnote("something else")


def test_end_dates() -> None:
    """The owner hears about VAT ending a month ahead."""
    sources = {"rates": parse_rates_file(rates_file(), date.max)}
    assert not check_end_dates(sources, date(2027, 2, 15))
    assert check_end_dates(sources, date(2027, 3, 8))
