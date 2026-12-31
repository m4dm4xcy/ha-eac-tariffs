# Working on this project

## VAT and RES fund rates

They live in [`custom_components/eac_tariffs/rates.json`](custom_components/eac_tariffs/rates.json). Every Home Assistant with this integration reads the file from the `main` branch once a day. To change a rate:

1. Give the current entry its last day in `to`, and add a new entry after it. Use `null` in `to` when no end is known.
2. Change `updated` to today. Without this the change is ignored.

Only add rates that are confirmed, by a real bill or an official text. When a rate runs out with nothing after it, users keep the last one and see a warning.

## Weekly cross-check

The **Cross-check** workflow compares our prices with EAC's appliance cost sheet, electricity-calculator.cy and the EU VAT service. When something differs it fails, and GitHub emails the owner. A failure means "have a look", not that our price is wrong. The EU service said 9% while real bills charged 5%, so only a change there is reported.

GitHub pauses scheduled workflows after 60 days without activity in the repository. It sends an email first; one click keeps them on.

## Tests

They need Linux (or WSL on Windows) and Python 3.14.

```bash
pip install -r requirements_test.txt
ruff check . && ruff format --check .
pytest
python -m scripts.crosscheck   # reads the live pages
```

The pages in `tests/fixtures` are excerpts, saved on 29 December 2026.

Never add names, addresses, account numbers or bill files.
