# PLAN.md: SpecVision Dubai custom-order agent

Status: **approved; section 2 corrected after reading the repos.**

> **Update:** the four repos have now been read (read-only). Section 2 is verified and corrected. Notable changes from the first draft: SpecVision is rings-only and USD, Altossa and the memory platform are TypeScript (so only their patterns carry over), and the "Photo-to-CAD" repo is a furniture tool, so it is out of scope.

## 1. Repo layout (this repo, Python 3.11+)

```
backend/
  app/
    llm/            # one LLMProvider interface + adapters (Groq, Anthropic, fake for tests)
    pricing/        # pure Python engine, no I/O except via repositories
    numcheck/       # number extraction + comparison guard
    tools/          # the 10 typed tools
    planner/        # loop, state, message templates (en/ar)
    approval/       # approval state machine
    docs/           # quote PDF, job ticket
    watcher/        # gold-rate watcher + re-price
    privacy/        # retention purge
    db/             # SQLAlchemy models, migrations (SQLite dev, Postgres-ready)
    api/            # FastAPI routes
  tests/
  data/             # sample price_book, gold_rate_log CSVs
  eval/             # 50-request test set + report script
frontend/           # React: chat, approval screen, trace view; Three.js GLB viewer
docs/
```

## 2. Reuse vs new

Verified by reading the four repos (read-only; nothing in them is modified). Code is **copied/ported into this repo**, never imported across repos.

| Area | What actually exists | Decision |
| --- | --- | --- |
| Spec extraction (SpecVision `services/extraction.py`, `llm/offline_extractor.py`, `models/extraction_raw.py`, `specification_builder.py`) | Rings only. LLM JSON extraction with bounded retry, JSON repair, primary/fallback model and safe degradation to a regex-based offline extractor. Confidence is `high/medium/low`, computed in code from "stated literally vs inferred" and never self-reported by the LLM. | **Port.** Generalise from rings to the piece types in the spec schema, and map `high/medium/low` to numeric 0.9/0.65/0.3 (the schema's numeric confidence). Keep the retry, fallback and offline-extractor design. |
| Plausibility checks (SpecVision `services/confidence.py`) | Range checks (carat, ring size US, band width, side-stone count), metal/purity contradiction check, CV-vs-brief disagreement flag. | **Port**, adding UAE ring sizes and the AED/karat vocabulary (24/22/21/18/14/9). 21K and 9K are missing from SpecVision's purity enum. |
| Inventory match (SpecVision `services/matching.py`, `core/matching_weights.py`, `data/inventory.json`) | Deterministic weighted attribute scoring with per-attribute explanations and a stable top-N. Catalog is 30-odd synthetic **ring** items priced in **USD** as a flat `unit_price`. | **Port the scorer.** Replace the catalog with `price_book` stock rows (weight in grams, AED). Drop SpecVision's `unit_price`. |
| Pricing (SpecVision `services/pricing.py`) | `catalog price + carat/side-stone upcharge`, in USD, with no gold-rate and no VAT. | **Replace, not port.** The new engine is gold-rate based. Only the "every adjustment is auditable" idea carries over. |
| CV (SpecVision `services/cv_pipeline.py`) | Classical OpenCV (CLAHE, Hough circles, contours) counting visible side stones, with quality warnings. | **Port** as a supporting signal inside `extract_spec`. OpenCV is an optional dependency, so core tests run without it. |
| Preview (SpecVision `services/generation/image/*`) | Provider interface with ComfyUI (local SDXL img2img), OpenAI and an offline watermarked fixture, plus OpenCV recolour post-processing and a prompt builder. | **Port** behind `render_preview`, wrapped in a hard timeout. |
| 3D (SpecVision `services/generation/threed/*`) | Meshy image-to-3D async job plus polling, and an offline demo GLB. | **Port** the same way. The result carries a "not manufacturing CAD" disclaimer. |
| LLM access (SpecVision `services/llm/base.py`, `groq_provider.py`) | Small `LLMProvider` ABC (`generate_json`) plus a Groq (OpenAI-compatible) adapter on `httpx`. | **Port and extend** with `generate_text` and tool choice. One key, no rotation. |
| Settings (SpecVision `core/config.py`) | pydantic-settings, offline/live mode, per-feature provider switches. | **Port the pattern**, adding retention, VAT, thresholds. |
| "LLM never touches prices" (Altossa Catalog Agent) | **TypeScript** (Vite/Express). Prices come only from parsed `prices.json`. The LLM only resolves intent. A regression suite of 8 gates and 85 permanent queries checks that every returned number exists verbatim in source. | **Port the pattern, not the code.** It becomes the number check plus golden-quote fixtures, and a `regression` test group that fails if any outgoing number is not in the pricing output. |
| Customer memory (Design Intelligence Platform) | **TypeScript** (Next.js and Supabase). Conversation rows, rolling summaries, a recent-message window, and project isolation (an id from another project starts a fresh conversation). | **Port the pattern.** Python `customers`, `conversations`, `customer_profile` tables with the same isolation rule and a summary. |
| Photo-to-CAD (`D:\Altossa\DXF`) | **Furniture** photo to DXF vectoriser, plus a LoRA fine-tune for line art. It is not a jewellery pipeline and it is not the PyQt app from your description. | **Dropped from scope.** The `job_ticket.drawing_path` field stays as an optional hook for later. |
| Everything else | none | Pricing engine, number check, planner, audit log, approval screen, quote PDF, job ticket, rate watcher, Arabic, trace view, retention, eval set |

Toolchain note: this machine has Python 3.14. I'll pin loosely and avoid heavy native dependencies in the core path (pricing, number check, planner), so tests run anywhere.

## 3. Concrete schemas

### 3.1 `spec` (JSON, one per request, versioned)

Every field is an object `{value, confidence, source}`. `confidence` is 0.0 to 1.0. `source` is one of `photo | text | customer_answer | jeweller_edit | default`. Absent fields have `value: null, confidence: 0`.

```json
{
  "spec_id": "spc_...",
  "request_id": "req_...",
  "version": 1,
  "language": "en | ar",
  "piece_type":   {"value": "ring | necklace | bracelet | earrings | pendant | bangle | other", "confidence": 0.93, "source": "photo"},
  "metal":        {"value": "gold | platinum | silver", "confidence": 0.9, "source": "text"},
  "karat":        {"value": 18, "confidence": 0.95, "source": "text"},
  "colour":       {"value": "yellow | white | rose", "confidence": 0.8, "source": "text"},
  "stones":       {"value": [{"type": "diamond", "count": 1, "carat_each": 0.5, "quality": "VS1-G", "setting": "solitaire"}], "confidence": 0.6, "source": "photo"},
  "size":         {"value": {"kind": "ring_size_ae | length_cm | diameter_mm", "number": 14}, "confidence": 0.0, "source": null},
  "style_notes":  {"value": "free text", "confidence": 0.7, "source": "text"},
  "engraving":    {"value": null, "confidence": 0, "source": null},
  "budget_aed":   {"value": {"max": 6000}, "confidence": 0.9, "source": "text"},
  "reference_images": ["img_..."],
  "flags": ["low_confidence:stones", "missing:size"],
  "overall_confidence": 0.74
}
```

Note: `budget_aed` is a number the customer supplied. It is stored and shown, and the number check treats it as customer-provided, not agent-generated. Numbers in `spec` never feed pricing except `karat`, `stones` and `size`.

Thresholds (configurable): a field with confidence < 0.6 triggers `ask_customer`. A field with confidence < 0.75 is flagged for the jeweller.

### 3.2 `price_book` (one table, typed rows)

One table with a `row_type` discriminator keeps "every output line carries a source row id" simple: one id space.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | TEXT PK | e.g. `pb_000123`, the id cited on every price line |
| `row_type` | TEXT | `stock_piece`, `making_rule`, `stone_rate`, `weight_band` |
| `active` | BOOL | soft delete |
| `effective_from` / `effective_to` | DATE | nullable `effective_to` |
| `sku` | TEXT | stock only |
| `name_en` / `name_ar` | TEXT | stock only |
| `piece_type` | TEXT | all types |
| `metal` / `karat` / `colour` | TEXT / INT / TEXT | karat in 24, 22, 21, 18, 14, 9 |
| `weight_g` | NUMERIC(8,3) | stock exact weight |
| `weight_min_g` / `weight_max_g` | NUMERIC(8,3) | `weight_band`: custom range by piece_type and size class |
| `size_class` | TEXT | `weight_band`, e.g. `small | medium | large` |
| `stones_json` | JSON | stock: actual stones; each carries a `stone_rate` id |
| `stock_qty` | INT | stock only |
| `image_path` | TEXT | stock only |
| `making_type` | TEXT | `making_rule`: `per_gram | percent | flat` |
| `making_value` | NUMERIC | AED/g, percent of metal value, or AED |
| `making_min_aed` | NUMERIC | floor |
| `stone_type` / `stone_quality` | TEXT | `stone_rate` |
| `stone_unit` | TEXT | `per_carat | per_piece` |
| `stone_price_aed` | NUMERIC | |
| `making_rule_id` | TEXT FK | stock: the rule used, or null with a fixed `making_override_aed` |
| `making_override_aed` | NUMERIC | optional |
| `updated_at` / `updated_by` | TIMESTAMP / TEXT | |

Money is stored and computed as `Decimal`, quantised to 0.01 AED, never as floats. VAT rate is config (default 5%) and appears as its own price line with the config key as its source id.

### 3.3 `gold_rate_log` (append-only)

| Column | Type | Notes |
| --- | --- | --- |
| `id` | TEXT PK | `gr_000045`, cited on price lines |
| `karat` | INT | 24, 22, 21, 18, 14, 9 |
| `rate_aed_per_g` | NUMERIC(10,2) | |
| `source` | TEXT | `manual` (shop enters daily) or a licensed API name |
| `entered_by` | TEXT | user or `system` |
| `effective_at` | TIMESTAMP | |
| `created_at` | TIMESTAMP | |
| `note` | TEXT | optional |

The current rate for a karat is the latest `effective_at <= now`. Rows are never edited. A correction is a new row. The brief's open question about an allowed rate source is why `manual` is the default.

### 3.4 Supporting tables (outline)

- `requests` and `messages`: conversation and language.
- `quotes`: `quote_id`, `spec_id`, `version`, `kind` (`exact|range`), `lines_json`, `total_low`, `total_high`, `gold_rate_ids`, `status` (`draft|pending_approval|approved|sent|rejected|superseded`), `approved_by`.
- `audit_log`: `id`, `request_id`, `step_no`, `tool`, `input_json`, `output_json`, `confidence`, `latency_ms`, `error`, `ts`.
- `job_tickets`, `reminders`, `customers` (phone and photos carry `expires_at`), `number_check_log`.

## 4. Pricing semantics

- **Stock piece, exact:** `metal = weight_g * rate[karat]`, plus making (by rule), plus stones, then VAT on the subtotal.
- **Custom piece, range:** weight from `weight_band` min and max, giving low and high. Stones and making use the same rules. The quote is labelled "estimate, weight to be confirmed by jeweller". The jeweller can enter a confirmed weight on the approval screen, which converts it to an exact quote.
- Every line: `{label, amount, formula, source_row_id}`. The gold line cites `gold_rate_log.id`, the making line a `price_book.id`, and VAT the config key.

## 5. How the rules are enforced

- The LLM returns tool choices and text containing placeholders such as `{total_low}`. Code fills them. A template that has a digit literal written by the LLM fails validation.
- The number check extracts every number from outgoing text or PDF, handling Arabic-Indic digits and thousands separators, and compares them to the pricing output plus the allowed customer-supplied numbers. A mismatch blocks the send and writes to `number_check_log`.
- `send_quote` refuses unless `quotes.status = approved` and the check passed. This is code, not a prompt.
- Retention: a purge job deletes photos and phone numbers past `RETENTION_DAYS`, plus a consent flag at intake.

## 6. Build order and commits

As in your message: pricing, number check, tools, planner, approval screen, PDF/ticket/reminder/re-price, Arabic, trace view. Each step ends with passing tests and its own commit. The repo currently has no commits, so the first commit will be this PLAN.md plus the project skeleton if you approve.

Tests: `pytest` for the backend. The pricing engine gets table-driven tests with hand-computed quotes (the brief asks for 30; I'll start with about 15 and grow it). The fake LLM provider makes planner tests deterministic. The eval script `eval/run_eval.py` reports time-to-quote and number mismatches over the sample requests.

## 7. Decisions made (from your answers)

- Everything is built in this repo. Code from the other repos is copied in, never imported live, and those repos are never modified.
- VAT 5% on the subtotal. Making charge supports `per_gram`, `percent` and `flat`, with a per-SKU override in `price_book`.
- AED only. Karats 24/22/21/18/14/9. Groq with one key. SQLite for dev, Postgres-compatible (SQLAlchemy).
- Assumptions made along the way are recorded in `NOTES.md`.
