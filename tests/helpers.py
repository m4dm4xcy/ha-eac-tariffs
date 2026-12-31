"""Shared test data."""

import json
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"
ROOT = Path(__file__).parent.parent


def page(name: str) -> str:
    """Return a saved EAC page."""
    return (FIXTURES / f"{name}_2026-12-29.html").read_text(encoding="utf-8")


def rates_file() -> dict:
    """Return the rates file shipped with the integration."""
    path = ROOT / "custom_components" / "eac_tariffs" / "rates.json"
    return json.loads(path.read_text(encoding="utf-8"))
