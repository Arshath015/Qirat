# Qirat: custom jewellery order agent (Dubai)

An agent that runs a jewellery shop's custom-order desk. A customer sends a photo and/or a description (English or
Arabic) and the agent reads the spec, asks only what is missing, matches stock, prices it at today's gold rate,
renders a labelled illustration, and sends the request to the jeweller. **After the jeweller approves**, it sends the
quote PDF, opens the workshop job, and re-prices if gold moves. Full plan: [`docs/project-brief.md`](docs/project-brief.md),
build plan and schemas: [`PLAN.md`](PLAN.md), assumptions and decisions: [`NOTES.md`](NOTES.md).

The LLM plans; plain code makes and checks every number.

* The LLM never writes a number and never builds tool arguments. It only picks among the *legal* next moves, and sees a
  state summary with no amounts. Customer text comes from digit-free templates; code injects the numbers.
* The pricing engine (`app/pricing`) is pure Python on `Decimal`. Every line carries the id of its source row.
* The number check (`app/numcheck`) compares every number in an outgoing message **and PDF** with the pricing output and
  blocks and logs on a mismatch.
* `send_quote` refuses anything the jeweller has not approved. Nothing reaches the customer otherwise.

## Run it

```powershell
python -m venv .venv ; .venv\Scripts\pip install -e "backend[dev,pdf]"      # or: pip install -r in pyproject
cd backend
python -m app.seed                                   # sample price book and gold rates (NOT real prices)
uvicorn app.api.main:create_app --factory --port 8000
cd ..\frontend ; npm install ; npm run dev   # http://localhost:5173: /size = manual sizing guide; /chat = customer chat; /jeweller = dashboard
```

The standalone `/size` portal uses direct measurements in millimetres: the inside diameter of a ring or bangle, or the
length around a finger or hand measured with paper or thread. It does not use a camera or require screen calibration.
Ring results show both US and EU sizes. The measurement is only attached to a chat if the customer chooses to send the
result; a jeweller should confirm fit before making a piece.

Quotes include a clearly labelled front/side/top concept illustration when preview generation succeeds. The default
offline renderer draws a schematic; the optional local ComfyUI provider uses the requested details in an image prompt.
Neither is manufacturing artwork or a guarantee of the final piece.

Development conversation recordings can include an issue note, saved alongside the transcript and included in its
Markdown export.

The demo opens the dashboard without a sign-in page (the frontend sends the demo token `dev-token`). For a real deployment set `QIRAT_JEWELLER_TOKEN` (**change it**) and build the frontend with `VITE_REQUIRE_SIGNIN=true` to bring the sign-in page back. Config is in `backend/app/config.py`
(env prefix `QIRAT_`): LLM provider (`fake` or `groq` + `QIRAT_GROQ_API_KEY`), `QIRAT_RETENTION_DAYS`,
`QIRAT_REPRICE_THRESHOLD_PCT`, preview provider (`offline_demo` or `comfyui`), `QIRAT_PLANNER_USE_LLM`, and more.
With no LLM configured everything still works from the deterministic rules and templates.

## Deploy (Vercel)

One project, one URL: `Dockerfile.vercel` builds the frontend and runs it with the API in a single container. Import the
repository in Vercel (root directory = repository root) and set these environment variables: `QIRAT_LLM_PROVIDER=groq`,
`QIRAT_PLANNER_USE_LLM=true`, `GROQ_API_KEY_1..N`. Without keys it still runs on rules and templates
(`QIRAT_LLM_PROVIDER=fake`).

This is a public demo setup: sample prices, the jeweller dashboard open to anyone, and a SQLite database in `/tmp` that
resets when the container is idle or redeployed. Do not enter real personal data.

## The LLM (Groq)

Put `GROQ_API_KEY_1`, `GROQ_API_KEY_2`, ... in `backend/.env` (gitignored) and set `QIRAT_LLM_PROVIDER=groq`. Keys are tried in
priority order and fail over automatically (a rate-limited key is parked for exactly as long as Groq says). Models:
`openai/gpt-oss-120b` for language, `openai/gpt-oss-20b` as fallback, `qwen/qwen3.8-27b` for photos. The model **understands**
every message (including "make the centre stone a bit smaller, budget around AED 5,000") and **words** every reply, but it
never writes a number: it rewrites a draft around placeholders, its text is validated (no digits or number words of its own,
no dropped or added questions, required placeholders present), and anything that fails falls back to the template.
`python -m eval.live_chat` plays a conversation against the real model.

Maintenance (re-price watched quotes, due follow-ups, privacy purge): `python -m app.maintenance`, or
`POST /api/jeweller/maintenance/run`, or `QIRAT_MAINTENANCE_INTERVAL_SECONDS`.

## Tests and eval

```powershell
cd backend ; python -m pytest -q                      # 1069 passed
cd frontend ; npm test -- --run ; npm run build       # 101 tests, typecheck, production build
cd backend ; python -m eval.run_eval                  # 50 sample requests: time to quote and number mismatches
cd backend ; python -m eval.run_eval --adversarial-llm  # a planner LLM that tries to skip approval and slip numbers in
```

Latest results are in `backend/eval/results/latest.md` and `adversarial.md`. On the sample set (English, Arabic, mixed,
missing information, injection attempts, implausible values, unsupported metals): **50/50 outcomes as expected,
0 number mismatches across ~1,260 numbers in outbound messages and PDFs, median machine time to quote ~40 ms** (excludes
human reply and approval time; offline preview, no LLM). The adversarial run gives the same outcomes and the same zero,
with ~97 illegal LLM moves caught and logged. These are runs on a synthetic catalogue, not field measurements.

## Photos

Attach a photo on any message (with consent). Without any API key the app reads the **metal colour** and the **number of
visible small stones** with OpenCV, tells the customer what it saw so they can correct it, and shows the photo and the
reading to the jeweller. Karat, weight, size and stone type cannot be read from a photo, so they are asked. With a Groq key
(`QIRAT_LLM_PROVIDER=groq`) a vision model also reads the piece type and style. Try `samples/ring_rose_gold_3_stones.png`.

## Layout

```
backend/app/pricing    pricing engine, price_book / gold_rate_log (append-only)
backend/app/numcheck   number extraction + guard + log
backend/app/spec       spec schema (per-field confidence), EN/AR rules, LLM gap-filling
backend/app/inventory  stock matching (ported from SpecVision AI)
backend/app/tools      the ten typed tools    backend/app/planner  legal moves, loop, audit log
backend/app/approval   approve / reject / edit + re-price      backend/app/watcher  rate watch, reminders, accept
backend/app/docs       quote PDF               backend/app/privacy  retention purge
backend/app/api        FastAPI (customer chat, jeweller, sizing, local test recorder)
frontend/              React: landing, size portal, WhatsApp-style chat, jeweller dashboard
```

## Before you launch (open items from the brief, not done by code)

The sample data is illustrative; replace the price book and enter real gold rates. Confirm a licensed or shop-entered
gold-rate source, the image model licence, the competition's originality and IP terms, and review the Arabic copy
with a native-speaking jeweller. Replace the shared-secret jeweller token with real staff authentication, add rate
limiting, and move from `create_all` to migrations. See `NOTES.md` for the full list of known limits.
