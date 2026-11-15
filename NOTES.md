# NOTES: assumptions and decisions

Judgement calls made while building, so they can be reviewed in one place.

## Conventions
- Run tests: `cd backend && ../.venv/Scripts/python -m pytest -q` (venv at `.venv`, Python 3.14 here, `>=3.11` supported).
- All datetimes are **naive UTC**. The pricing engine takes `now` as a parameter and never reads the clock.
- Money is `Decimal`, rounded half-up to 0.01 per line. VAT is charged on the sum of the rounded lines, so the printed lines always add up to the printed total.
- The four source repos under `D:\Projects\SpecVision AI` and `D:\Altossa\*` are **read-only** for this project. Code is copied into this repo.

## Step 1: pricing engine
- Only **gold** is priced (the gold rate log has karats 24/22/21/18/14/9). Platinum/silver would need their own rate log, so they are out of scope.
- Making rule selection for custom pieces: the most specific active rule wins (piece_type and karat match beat wildcards), ties broken by lowest id.
- A stock piece uses its `making_override_aed` if set, else its `making_rule_id`, else the best-matching rule.
- Stone rates: exact `(type, quality)` match first, else the row with no quality. No row means the engine refuses.
- The engine **refuses** (typed exceptions) instead of guessing: missing/stale rate, no weight band, no stone rate, missing carat for a per-carat stone. The planner turns `MissingInputError` into a question for the customer.
- A jeweller-entered making charge and a jeweller-confirmed weight appear as source ids `jeweller_override` and `jeweller_confirmed_weight`. These are not table rows. VAT's source is `config:vat_rate`.
- `max_rate_age_hours` defaults to 36 in settings. The engine itself has no default.

## Step 2: number check
- Allowed numbers for a quote = every Decimal in the pricing `Quote` (lines, subtotals, totals, weights, rate, karat, VAT %) plus numbers inside the engine's own `formula` strings (stone counts, carats, per-gram rates), plus any number the customer supplied (e.g. budget) that the caller declares.
- Quote messages must also **contain** the total(s); a range quote must show both ends (`require_totals`).
- Identifiers (`SKU-001`, `gr_000001`, `Q-2026-0042`), ISO dates and clock times are ignored. Numbers written as words are not detected; templates never emit them.
- Every check is logged to `number_check_log` (ok and blocked), which also feeds the eval report's mismatch count.
- Arabic output uses Arabic-Indic digits; the check reads both scripts.
