"""Read prices from the EAC web pages.

Every reader takes the page HTML and returns plain, JSON-friendly data with
prices as decimal strings in EUR. If a page does not look exactly as expected a
ParseError is raised, so that the last good prices are kept instead.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from itertools import pairwise
import re
from typing import Any

MONTHS = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)

# Accepted ranges, EUR per kWh unless noted. Wide enough for real changes,
# narrow enough to catch a misread page (for example cent read as EUR).
FUEL_RANGE = (Decimal("-0.20"), Decimal("0.40"))
GENERATION_RANGE = (Decimal("0.02"), Decimal("0.60"))
NETWORK_RANGE = (Decimal("0.005"), Decimal("0.20"))
ANCILLARY_RANGE = (Decimal(0), Decimal("0.05"))
PSO_RANGE = (Decimal(0), Decimal("0.02"))
METER_READING_RANGE = (Decimal(0), Decimal(20))  # EUR per bill
SUPPLY_RANGE = (Decimal(0), Decimal(60))  # EUR per bill
VAT_RANGE = (Decimal(0), Decimal("0.30"))
RES_RANGE = (Decimal(0), Decimal("0.05"))

# Newest fuel price may be at most this many months behind today.
MAX_FUEL_AGE_MONTHS = 2


class ParseError(ValueError):
    """The source does not look as expected."""


class _TableExtractor(HTMLParser):
    """Collect tables as grids of text, with row and column spans filled in."""

    _SKIP = ("script", "style")

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self.before: list[str] = []  # text since the previous table
        self.text: list[str] = []
        self._pending: list[str] = []
        self._rows: list[list[tuple[str, int, int]]] | None = None
        self._cell: list[str] | None = None
        self._span = (1, 1)
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self._skip += 1
        elif tag == "table":
            self._rows = []
            self.before.append(_clean(" ".join(self._pending)))
            self._pending = []
        elif self._rows is None:
            return
        elif tag == "tr":
            self._end_cell()
            self._rows.append([])
        elif tag in ("td", "th"):
            self._end_cell()
            values = dict(attrs)
            self._span = (_span(values.get("rowspan")), _span(values.get("colspan")))
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in ("td", "th", "tr"):
            self._end_cell()
        elif tag == "table" and self._rows is not None:
            self._end_cell()
            self.tables.append(_to_grid(self._rows))
            self._rows = None

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        self.text.append(data)
        if self._cell is not None:
            self._cell.append(data)
        elif self._rows is None:
            self._pending.append(data)

    def _end_cell(self) -> None:
        if self._cell is not None and self._rows:
            self._rows[-1].append((_clean(" ".join(self._cell)), *self._span))
        self._cell = None


def _span(value: str | None) -> int:
    """Read a rowspan or colspan the way a browser does: anything odd is 1."""
    if value and value.isascii() and value.isdigit():
        return min(max(int(value[:4]), 1), 100)
    return 1


def _clean(text: str) -> str:
    """Drop zero-width characters and collapse white space."""
    return " ".join(re.sub(r"[\u200b-\u200f\ufeff]", "", text).split())


def _to_grid(rows: list[list[tuple[str, int, int]]]) -> list[list[str]]:
    cells: dict[tuple[int, int], str] = {}
    for y, row in enumerate(rows):
        x = 0
        for text, rowspan, colspan in row:
            while (y, x) in cells:
                x += 1
            for dy in range(min(rowspan, len(rows) - y)):
                for dx in range(colspan):
                    cells[(y + dy, x + dx)] = text
            x += colspan
    width = max((x for _, x in cells), default=-1) + 1
    return [[cells.get((y, x), "") for x in range(width)] for y in range(len(rows))]


def _extract(html: str) -> _TableExtractor:
    extractor = _TableExtractor()
    extractor.feed(html)
    extractor.close()
    return extractor


def parse_number(text: str) -> Decimal | None:
    """Read a number with a decimal comma or point. Blank gives None."""
    text = _clean(text).replace("\u2212", "-").replace("\u2013", "-").replace(" ", "")
    if text in ("", "-"):
        return None
    if not re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?", text):
        raise ParseError(f"not a number: {text[:30]!r}")
    return Decimal(text.replace(",", "."))


def _check(name: str, value: Decimal | None, limits: tuple[Decimal, Decimal]) -> str:
    if value is None:
        raise ParseError(f"{name} is missing")
    if not limits[0] <= value <= limits[1]:
        raise ParseError(f"{name} is outside the expected range: {value}")
    return format(value.normalize(), "f")


def parse_fuel(html: str, today: date) -> dict[str, str]:
    """Return the fuel adjustment per bi-monthly billing month: {"2026-12": "0.096314"}.

    Months without a price yet are left out, so the result can be empty.
    """
    for grid in _extract(html).tables:
        if len(grid) > 2 and any("fuel adjustment" in c.lower() for c in grid[0]):
            break
    else:
        raise ParseError("fuel table not found")

    # The heading takes two rows; joining them names every column.
    heads = [f"{a} {b}".lower() for a, b in zip(grid[0], grid[1], strict=True)]

    def column(*words: str) -> int:
        found = [i for i, h in enumerate(heads) if all(w in h for w in words)]
        if len(found) != 1:
            raise ParseError(f"fuel table column not found: {' '.join(words)}")
        return found[0]

    month_col = column("bimonthly", "consumers")
    total_col = column("total")
    revised_col = column("revised")
    voltage_cols = [i for i, h in enumerate(heads) if "voltage" in h]
    if not voltage_cols or "cent" not in heads[revised_col]:
        raise ParseError("fuel table headings changed")

    rows: list[tuple[int, int | None, Decimal | None]] = []
    for row in grid[2:]:
        levels = {row[i].upper() for i in voltage_cols}
        if "LOW" not in levels:
            continue
        if levels != {"LOW"}:
            raise ParseError("fuel table voltage labels do not agree")
        match = re.fullmatch(r"([a-z]+)\s*(\d{4})?", row[month_col].lower())
        if not match or match[1] not in MONTHS:
            raise ParseError(f"unknown month: {row[month_col][:30]!r}")
        value = parse_number(row[revised_col])
        if value is None:
            value = parse_number(row[total_col])
        year = int(match[2]) if match[2] else None
        rows.append((MONTHS.index(match[1]), year, value))

    months = _number_months(rows, today)
    return {
        f"{number // 12}-{number % 12 + 1:02d}": _check(
            "fuel price", value / 100, FUEL_RANGE
        )
        for number, (_, _, value) in zip(months, rows, strict=True)
        if value is not None
    }


def merge_fuel(
    known: dict[str, str], new: dict[str, str], today: date
) -> dict[str, str]:
    """Add newly read months to the known ones.

    EAC may start a new table for the new year with blank months, or publish a
    month early. Neither may lose the price that is still in force.
    """
    merged = {**known, **new}
    usable = [month for month in merged if month <= f"{today:%Y-%m}"]
    if usable:
        year, month = map(int, max(usable).split("-"))
        age = (today.year - year) * 12 + today.month - month
        if age <= MAX_FUEL_AGE_MONTHS:
            return merged
    raise ParseError("no recent fuel price")


def _number_months(
    rows: list[tuple[int, int | None, Decimal | None]], today: date
) -> list[int]:
    """Give each row an absolute month number, as most rows carry no year."""
    if not rows:
        raise ParseError("no low voltage rows in the fuel table")
    for (previous, _, _), (month, _, _) in pairwise(rows):
        if month != (previous + 1) % 12:
            raise ParseError("fuel months are not in order")

    anchors = {year * 12 + month - i for i, (month, year, _) in enumerate(rows) if year}
    if len(anchors) > 1:
        raise ParseError("fuel table years do not agree")
    if anchors:
        first = anchors.pop()
    else:
        # No year anywhere: the last filled month is this month at the latest,
        # or next month when a price is published early.
        filled = [i for i, row in enumerate(rows) if row[2] is not None]
        if not filled:
            return [0] * len(rows)  # nothing to date
        next_month = today.year * 12 + today.month
        behind = (next_month - rows[filled[-1]][0]) % 12
        first = next_month - behind - filled[-1]
    return [first + i for i in range(len(rows))]


def parse_tariffs(html: str) -> dict[str, dict[str, Any]]:
    """Return the charges for tariffs 01 and 02.

    The fuel figure on this page is an old example and is ignored on purpose.
    """
    page = _extract(html)
    result: dict[str, dict[str, Any]] = {}
    for before, grid in zip(page.before, page.tables, strict=False):
        codes = re.findall(r"code\s*(\d{2})", before, re.IGNORECASE)
        if codes and codes[-1] in ("01", "02"):
            if codes[-1] in result:
                raise ParseError(f"tariff {codes[-1]} is listed twice")
            result[codes[-1]] = _parse_tariff(grid, two_rate=codes[-1] == "02")
    if set(result) != {"01", "02"}:
        raise ParseError("tariff tables 01 and 02 not found")
    return result


def _parse_tariff(grid: list[list[str]], *, two_rate: bool) -> dict[str, Any]:
    heads = [h.lower() for h in grid[1]] if len(grid) > 1 else []
    basic = [i for i, h in enumerate(heads) if "basic price" in h and "cent" in h]
    if len(basic) != 1 or "€" not in grid[0][-1]:
        raise ParseError("tariff table headings changed")

    def rows(label: str, count: int) -> list[list[str]]:
        found = [r for r in grid[2:] if r[0].lower().startswith(label)]
        if len(found) != count:
            raise ParseError(f"tariff row not found: {label}")
        return found

    periods = ("standard", "economy") if two_rate else ("standard",)
    charges: dict[str, dict[str, str]] = {period: {} for period in periods}
    for name, label, limits in (
        ("generation", "energy charge", GENERATION_RANGE),
        ("network", "network charge", NETWORK_RANGE),
        ("ancillary", "ancillary services charge", ANCILLARY_RANGE),
    ):
        for period, row in zip(periods, rows(label, len(periods)), strict=True):
            if two_rate and not row[1].lower().startswith(period):
                raise ParseError(f"tariff period not found: {period}")
            value = parse_number(row[basic[0]])
            charges[period][name] = _check(
                name, None if value is None else value / 100, limits
            )
    return {
        **charges,
        "meter_reading": _check(
            "meter reading",
            parse_number(rows("meter reading", 1)[0][-1]),
            METER_READING_RANGE,
        ),
        "supply": _check(
            "supply", parse_number(rows("supply", 1)[0][-1]), SUPPLY_RANGE
        ),
    }


_PSO = re.compile(
    r"from\D{0,5}(\d+[.,]\d+)\s*/\s*kwh\s+to\D{0,5}(\d+[.,]\d+)\s*/\s*kwh"
    r"\s+from\s+(\d{1,2})/(\d{1,2})/(\d{4})",
    re.IGNORECASE,
)


def parse_pso(html: str) -> list[dict[str, str | None]]:
    """Return the public service charge as dated rates, oldest first."""
    found = _PSO.findall(_clean(" ".join(_extract(html).text)))
    if not found:
        raise ParseError("public service charge sentence not found")
    changes = []
    for old, new, day, month, year in found:
        try:
            start = date(int(year), int(month), int(day))
        except ValueError as err:
            raise ParseError("public service charge has an invalid date") from err
        changes.append((start, parse_number(old), parse_number(new)))
    start, old_rate, new_rate = max(changes, key=lambda change: change[0])
    return [
        {"from": None, "rate": _check("public service", old_rate, PSO_RANGE)},
        {
            "from": start.isoformat(),
            "rate": _check("public service", new_rate, PSO_RANGE),
        },
    ]


def parse_rates_file(data: Any, today: date) -> dict[str, Any]:
    """Check the dated VAT and RES fund file and return a tidy copy."""
    try:
        updated = date.fromisoformat(data["updated"])
        # The newest file wins, so a mistyped future date would block every
        # later correction. One day of slack for clocks and time zones.
        if updated - timedelta(days=1) > today:
            raise ParseError("rates file is dated in the future")
        result: dict[str, Any] = {"updated": updated.isoformat()}
        for name, limits in (("vat", VAT_RANGE), ("res_fund", RES_RANGE)):
            entries = []
            previous_end: date | None = None
            for entry in data[name]:
                start = date.fromisoformat(entry["from"])
                end = date.fromisoformat(entry["to"]) if entry["to"] else None
                if entries and (previous_end is None or start <= previous_end):
                    raise ParseError(f"{name} periods overlap")
                if end and end < start:
                    raise ParseError(f"{name} period ends before it starts")
                previous_end = end
                entries.append(
                    {
                        "from": start.isoformat(),
                        "to": end.isoformat() if end else None,
                        "rate": _check(name, Decimal(str(entry["rate"])), limits),
                    }
                )
            if not entries:
                raise ParseError(f"{name} has no entries")
            result[name] = entries
    except (KeyError, TypeError, ValueError, InvalidOperation) as err:
        if isinstance(err, ParseError):
            raise
        raise ParseError(f"rates file is not valid: {err!r}") from err
    return result
