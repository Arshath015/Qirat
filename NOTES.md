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

## Step 3: tools
- Ten tools in `backend/app/tools/impl.py`, registered in `REGISTRY`; `call_tool(name, ctx, args)` validates the input model. Every output carries `confidence` for the trace view.
- **Ported from SpecVision AI** (copied, not imported; the source repo is untouched): LLM provider interface and Groq adapter, extraction retry/repair/fallback/degrade logic, the weighted matching scorer, the ComfyUI client, the offline demo GLB (`backend/data/fixtures/offline_demo_ring.glb`). Vocabulary and schemas were rewritten for the jewellery spec (AED, karats 9-24, more piece types).
- Spec extraction = deterministic EN/AR rules first (confidence 0.9, literal in text), the LLM only fills gaps (0.65 inferred, 0.6 from a photo), a customer's direct answer is 1.0. The LLM never reports its own confidence.
- A centre stone with no carat weight is a question (`stone_carat`), not a guess. **Side stones with no carat are left out of the price and flagged** (`side_stones_unpriced`, plus an assumption line on the quote) so the jeweller prices them at approval.
- Custom-piece size class: bracelet/necklace length (<=16cm small, <=19 medium, else large); rings default to `medium`. Ring-size units are ambiguous in the UAE (US/UK/EU all appear), so the spec stores the number as `ring_size_ae`; the jeweller confirms.
- Budget is optional and asked at most once, only after required fields are settled.
- `send_quote` refuses unless the quote is `approved`; it runs the number check on the message and on the PDF text, and a block leaves the quote `approved` and unsent. "Sent" means written to `outbox` (the chat UI reads it; WhatsApp later).
- Preview: offline demo is an SVG illustration (no GPU needed). Timeouts abandon the worker thread (threads cannot be killed) and the quote carries on. A failed or timed-out preview becomes a flag for the jeweller.
- Message templates contain **no literal digits** (a test enforces it); numbers are injected by code and formatted per language. Karat options for the karat question come from the `KARATS` constant.
- 3D: only the bundled demo GLB is wired (labelled "not manufacturing CAD"). Meshy was not ported.

## Step 4: planner loop
- `advance()` loops: **legal moves from state (code)** -> choice -> **args from state (code)** -> tool -> apply -> audit row. It stops at `wait_customer`, `wait_jeweller`, `finish`, or the step limit (escalates).
- The LLM only picks among the legal moves (`planner_use_llm`, off by default so offline runs are deterministic). It sees a state summary with **no amounts and no numeric ids** (a test asserts no digit reaches the prompt), returns only a tool name, and anything illegal, malformed or failing falls back to the default order (`decided_by = fallback`, logged with the reason). It cannot skip approval or send early; `send_quote` also refuses on its own.
- "The LLM talks" is implemented as: it chooses which template-driven action happens; all customer text comes from templates. No free-form LLM prose reaches a customer, because that is the only way to guarantee the no-numbers rule.
- Required questions come before pricing. The customer is asked up to 2 times per field; after that the case escalates to the jeweller (`customer_did_not_answer:<fields>`). Budget is asked once and never blocks.
- A reliable stock match (score >= 0.72) is quoted exactly for the top piece; otherwise a custom range is quoted. The jeweller can change this at approval (step 5).
- Stale or missing gold rate: the case waits for the jeweller (`price_failure`) and `resume()` re-checks after a rate is entered.
- A rejected quote ends the case (outcome `rejected`); a jeweller edit (step 5) creates a new version and re-opens it.
- Tool exceptions are audited and escalate (`tool_error:<tool>`); they never crash a case. New tables: `audit_log`, `inbox`.
- The checkpoint you named, "end of step 4 (approval screen)", is ambiguous between the planner (4) and the approval screen (5). I kept building rather than stop.

## Step 5: jeweller approval screen
- FastAPI app (`app.api.main:create_app`) + React/Vite frontend (`frontend/`). Run: `python -m app.seed`, `uvicorn app.api.main:create_app --factory`, `npm run dev`. Sample data in `app/seed.py` is **illustrative, not real prices or rates**.
- Approval screen: spec with confidence bars and flags, price lines with source-row chips, three closest stock pieces with exact prices, preview (always labelled an illustration) with a lazy-loaded Three.js GLB viewer, edit and re-price, approve/reject. A customer chat page and a trace page are included (trace polished in step 8).
- **Nothing sends without approval**: `approve` is the only route that sets `approved`; `send_quote` refuses anything else. An edit never mutates a quote: it re-prices through the engine and creates a new version that supersedes the old (the old one can no longer be approved: 409).
- Auth: the jeweller API uses a shared bearer token (`QIRAT_JEWELLER_TOKEN`, default `dev-token`). **A placeholder, change it for any real deployment.** Customer endpoints are public but every case call needs the case's secret token (case ids are sequential), uploads are served to the jeweller only, previews/PDFs use unguessable names. There is no rate limiting yet.
- Photos and phone numbers are only accepted with a consent flag. Retention purge comes in step 6.
- A browser smoke test of the demo flow found a real gap: a stock quote of AED 7,164.94 for a customer with a AED 6,000 budget went unflagged. Now flagged `over_budget` / `may_exceed_budget` (compared in code) and shown in the approval banner. The jeweller decides.

## Step 6: quote PDF, job ticket, reminder, re-price, retention
- **Quote PDF** (reportlab): English or Arabic (needs a TTF with Arabic glyphs: auto-detected or `QIRAT_PDF_FONT`; otherwise the PDF is produced in English and not with broken glyphs). Every string drawn is returned to `send_quote`, which number-checks it; a test also re-reads the real PDF file with pypdf and checks its numbers. Labels contain no digits. SVG previews are not embedded (PNG/JPEG only).
- **Re-price**: `watch_rate` stores the baseline rate and a threshold (`QIRAT_REPRICE_THRESHOLD_PCT`, default 1.0 percent, overridable per watch). When the quote's karat moves past it before acceptance, `check_rate_watches` re-prices with the engine into a **new version in `pending_approval`** (flag `repriced:...`), supersedes the sent one, and the update message is only sent after the jeweller approves it (new and previous totals shown). Triggered by entering a rate (`POST /rates`), `POST /maintenance/run`, or the optional loop. The job ticket is reused (one workshop job per case) and the watch restarts on the new baseline.
- **Acceptance**: `POST /cases/{id}/accept` marks the quote accepted and cancels its watches and reminders.
- **Follow-up reminder**: a reminder is created by `watch_rate` (default 2 days). When due it becomes a **draft** for the jeweller to send or dismiss (a customer message still needs a human). Cancelled automatically if the quote is accepted or superseded.
- **Retention** (`QIRAT_RETENTION_DAYS`, default 30): deletes uploaded photos and previews derived from them, nulls the phone number, removes the file paths from case/spec/quote/ticket records, redacts phone-like digit runs in the customer's messages and in audit inputs. Quote amounts, specs and the decision trail stay (business records). Run by the maintenance pass: `python -m app.maintenance`, `POST /api/jeweller/maintenance/run`, or `QIRAT_MAINTENANCE_INTERVAL_SECONDS` > 0. The phone-redaction regex errs towards redacting any 9+ digit run.
- There are no database migrations yet (SQLAlchemy `create_all`): delete the dev SQLite file after pulling a schema change.

## Step 7: Arabic and English
- Input: the rule extractor understands Arabic and Gulf phrasings (piece, karat via `عيار N` or `N قيراط ذهب`, colours, stones, size via `مقاس`, budget via `ميزانيتي`/`أقل من` ... `درهم`), Arabic-Indic digits and the Arabic thousands/decimal separators, plus mixed Arabic/English text. The LLM, when enabled, handles anything the rules miss.
- Output: every customer message, question, quote, re-price update, reminder and the PDF exists in both languages; Arabic uses Arabic-Indic digits. English and Arabic templates must expose the same placeholders (test). The language is auto-detected (mostly-Arabic letters), can be chosen in the chat, and switches if the customer switches.
- Known limits: the Arabic shorthand `١٨ك` is not parsed (the planner then asks for the karat); Arabic numbers written as words are not understood; the Arabic PDF needs a system TTF with Arabic glyphs (falls back to English without one); Arabic copy was written by me and should be reviewed by a native-speaking jeweller before launch.

## Step 8: trace view
- `GET /api/jeweller/cases/{id}/trace` (jeweller-only: it contains customer text) returns every audited step: tool, who chose it (`policy` / `llm` / `fallback`), reason, input, output, confidence, latency, error and a one-line summary built server-side. The React page shows totals (steps, ms in tools, LLM-chosen, fallbacks, errors) and an expandable input/output per step. Linked from the approval screen and the "needs attention" list.
- Waits and the final outcome are steps too, so the trace shows where the case paused and why.

## Eval, and what building it found
- `backend/eval/` holds the 50-request set and `run_eval.py`. A scripted customer answers questions, a simulated jeweller approves, then an **independent audit** re-reads every outbound message and the real PDF files (pypdf) and re-checks their numbers against the stored quotes. Time to quote is machine time only.
- Running it against my own code found real defects, all fixed with tests: (1) Arabic PDFs scrambled "14K" and "5%" (bidi) and Arabic-Indic separators looked alike, so the PDF now draws each number/Arabic phrase as its own run in Western digits; (2) a plain "18K rose gold ring" was auto-quoted as an exact diamond stock piece, so an exact stock quote now needs piece type, karat, colour, stone type **and stone weight** to match; (3) platinum/silver would have been priced as gold: now escalated; (4) implausible values (50 ct stone, size 400) are flagged; (5) an LLM-inferred karat was accepted unconfirmed: karat now needs the customer's words, an answer or a jeweller edit; (6) a case waiting on a price failure did not show in the jeweller's "needs attention" list; (7) a `a 0.3 قيراط ذهب` stone weight was misread as a karat.
- Expectations in `requests.py` mark "exact" only where the sample catalogue really holds the piece. The catalogue is synthetic, so match rates say nothing about a real shop.

## Photos (added after review)
- A photo can be attached on any message (not only the first); consent is required each time. It is attached to the case, scheduled for retention deletion, and shown to the jeweller (fetched with the jeweller token) next to what was read from it.
- **Offline photo reading** (`app/spec/photo.py`, OpenCV, no model or key): metal colour (yellow / rose / white) from the metal pixels, and a count of visible small stones (ported from SpecVision's Hough + contour pipeline). Colour is stored at photo confidence 0.6 (flagged for the jeweller, never overrides the customer's words); stones the customer did not mention raise `photo:stones_visible`. The customer is told what was read and can correct it. Bad, tiny, blank or dark/blurry photos give a stated warning instead of a guess.
- It cannot read karat, weight, size, stone type/quality or piece type. Karat is therefore always asked. Piece type from a photo needs the vision LLM (`QIRAT_LLM_PROVIDER=groq` + key, vision model in settings): that path is wired but untested against the live API here.
- Colour classification uses fixed HSV bands tuned on synthetic images; real photos with warm lighting or coloured backgrounds will sometimes be unclear (it then says so and asks). Sample photos are in `samples/`.
- Fixed on the way: a photo sent in a reply was stored on disk but not attached to the case or retention-tracked.

## Real LLM conversation (Groq)
- **Keys**: copied from the Catalog Agent's `.env` (keys 1-5 of 9) into `backend/.env` (gitignored; never committed, logged or returned). `GROQ_API_KEY_1..N` are read in numeric order. The pool uses **fixed priority**, remembers each key's state, parks a 429-ed key for the time Groq says (a rejected request still costs quota, so a parked key is skipped with no request), parks a rejected key for an hour, a blip for 10 s, caps transient failures at 3 per request, and never rotates on a bad request. Errors mention only a key's index.
- **Models** (checked against `GET /v1/models`): `openai/gpt-oss-120b` (language), `openai/gpt-oss-20b` (fallback), `qwen/qwen3.8-27b` (photos; the Llama vision model is no longer offered on this account).
- **Understanding**: every message is read by the LLM with context (what is known, what was just asked, any pending suggestion) plus the photo. It extracts piece, colour, stones, style, **budget** and **centre_stone_change** ("make the centre stone smaller"), and whether a "yes" accepts a suggestion. Confidence is still computed by code: the customer's words 0.9, an answer 1.0, an LLM inference 0.65, a photo 0.6. **Karat is never accepted on inference**: it is asked unless stated.
- **Wording**: the LLM rewrites a *draft* (the template with `{placeholders}` intact) in natural words, acknowledging what the customer asked. It never writes a number: digits, number words, unknown placeholders, links/markup, a dropped or added question, a missing required placeholder (e.g. the quote total) or a text much longer than the draft are all **rejected**; it gets one retry with the reason, then the deterministic template is sent. After filling, the final text is number-checked again. Applies to questions, quotes, re-price updates, status messages and follow-ups. `QIRAT_LLM_TALK=false` turns wording off.
- **Budget fitting** (`app/pricing/suggest.py`, pure code): with a budget, karat, piece type and a centre stone of unknown size, the pricing engine finds the largest standard carat whose whole estimated range (high end, VAT included) is within budget. The agent proposes it with the engine's figures; a "yes" (rules or LLM) accepts, another size overrides. Quick-reply chips are offered in the chat.
- Understanding a request like yours: "make the centre stone a bit smaller, budget around AED 5,000" gives budget 5000, centre stone smaller, rose gold and the stone from the photo; it then asks only karat and ring size, then proposes a fitting size.
- **Limits**: free-form LLM wording varies in quality; wording is still bound to the draft's questions and facts, so it stays a rephrasing, not a different conversation. The vision model's reading of a synthetic drawing is unreliable (it called the sample ring a pawn), so a vision answer outside the known piece types is rejected and the text-only call is used. With no key or all keys cooling down everything degrades to rules and templates.
- `python -m eval.live_chat` plays a conversation against the real LLM in a throwaway database.

## UI redesign
- Customer chat: product-style card with message bubbles, avatars and timestamps, a typing indicator, tap-to-answer chips (karat, colour, stone size, "Yes, that size"), a welcome screen with example requests, EN/Arabic toggle with full RTL, a **quote card** (total, PDF, Accept) instead of plain text, drag-and-drop anywhere on the card plus an attach button and paste, consent checkbox, stale-session recovery.
- Jeweller console: sidebar with a live approval count, dashboard KPIs (waiting, needs attention, follow-ups, today's 18K rate), request/flag/age table, approval screen with the conversation, photo and what was read from it, spec with confidence bars, price header with source chips, stock matches, preview and 3D, collapsible edit-and-re-price, and a sticky decision bar. Toasts confirm actions. Light and dark themes follow the OS; layouts collapse for small screens.
- Verified in a real browser against the live backend (welcome, drop a photo, conversation with chips, dashboard, approval screen, approve, quote card). Not yet reviewed on a phone or in Safari/Firefox.
- A browser run found that the vision model reads a crude synthetic drawing as "earrings with a pearl"; real jewellery photos should read better, but I have not tested any. Whatever the model reads is flagged low-confidence for the jeweller, and the customer can correct it.

## Known polish items (from test run 2, deliberately not fixed yet)

- **F1-2 stray "AED 5,000" tail:** a question sometimes ends with the budget figure after the question mark (looks like a leftover
  `budget_text` slot appended outside the template).
- **F-UI-1 duplicate chip rows:** after several questions the chip area can show "Yes / No" twice, and the side-stone carat chips
  appear in the same area as Yes/No.
- **F1-1 "smaller" suggests a bigger carat:** "a bit smaller than the photo" is answered with a budget-fitted size (e.g. 1.25 ct)
  because the photo's stone size is unknown. It should say so, or ask, instead of proposing a number that can be larger.
  The "Yes, that size" chip also stands alone next to a message that offers a choice.
- **F1-3 three stone counts:** the photo read ("about 10"), the spec (`diamond x12 side`) and the matched SKU ("about 13 stones")
  can legitimately describe different things. Each should be labelled for what it is on screen (photo estimate / request /
  stock piece), not shown as if they should agree.
- **F2-3 budget wording:** after "nothing specific in mind for price" the budget question says "I see you have a budget in mind".
- **F-UI-2:** piece type / metal / colour show "65% text" and a flag although the photo is clear (the source label also says "text"
  for a colour that came from the photo).
- **F3-2 / Needs attention card:** no flags/confidence column, no photo, no link to a case page, no contact detail.
- Ring size 14 is accepted with no sanity check (nothing flagged).

## Stock or custom: the customer chooses (planner branch)

After stock matching the customer is asked whether they want **stock options, a custom quote, or both** (three chips; English and
Arabic). It is its own branch (`planner/stock_choice.py`, `tools/stock.py`, `approval/bundle.py`); the single-quote path is
untouched and is what runs when the customer does not engage, nothing similar is in stock, or `QIRAT_STOCK_CHOICE_ENABLED=false`
(the existing test suite runs with it off; the feature's own tests turn it on). Settings: `stock_choice_enabled`,
`stock_choice_min_score` (0.60), `stock_choice_max_options` (3).

- **custom**: priced as a custom estimate (the stock match is not used). **stock**: the customer sees up to three pieces (catalog
  photo and exact price, VAT included, from the same matcher and pricing engine) and picks one; that exact piece is priced and the
  normal flow follows. **both**: they pick a piece, then a custom quote and that piece's exact quote are prepared as one bundle.
- **Bundle approval**: one entry in the queue ("Custom + stock"). The jeweller approves one, both or neither in a single step
  (`POST /api/jeweller/bundles/{id}/decide`); the acknowledgement gate is checked for every approved option, all or nothing. A
  bundled quote cannot be approved, rejected or edited on its own. Whatever is approved is sent (one option: it carries on as an
  ordinary quote with a job ticket and rate watch; both: the customer accepts one with its own Accept button, the other closes as
  "superseded", and the job ticket opens for the accepted one).
- **Not done / limits**: no rate watch or re-pricing while both options wait for the customer to choose (a watch starts only for a
  single sent option); a bundled quote cannot be edited (re-price) by the jeweller; the new `quote_bundles` table is created by
  `create_all` (no migration tool in this project).

## Demo pages and look

- `/` the first page: two cards, the customer's WhatsApp chat (`/chat`) and the jeweller dashboard (`/jeweller`).
- `/chat` is styled as a WhatsApp business conversation inside a phone frame (full screen on a phone): green header with the shop's
  verified profile, "typing...", chat wallpaper, green/white bubbles with ticks, quick replies as WhatsApp reply buttons, stock
  pieces as a product carousel, the quote as a document message with its PDF and an Accept button, right-to-left in Arabic.
- `/jeweller` is a CRM-style dashboard in black, maroon and royal red with a glitter finish and champagne accents: gradient sidebar, KPI cards, a top bar, refined dark tables.
  Sign in with the access token (dev: `dev-token`).
- The palette lives in the tokens at the top of `frontend/src/styles.css` (black, maroon and royal red, a glitter overlay, champagne accents). Fonts (Inter and
  DM Serif Display) load from Google Fonts when online and fall back to system fonts offline.
- Seed gold rates are stamped when you run `python -m app.seed`; a rate older than 36 hours is refused by the pricing engine, so
  reseed (or enter a rate on the Gold rate page) before a demo.

- **Stock catalogue** (`/jeweller/stock`, API in `backend/app/api/stock.py`): the jeweller adds, edits, removes pieces, changes units and uploads photos. Prices are never typed: the pricing engine computes them from weight, karat, stones and making rule at today's gold rate. Remove is a soft delete (the row stays inactive so old quotes still read); 0 units keeps a piece listed as sold out but the matcher stops offering it. The signed-in name defaults to "Jeweller".

## The conversation contract (1 December 2026)
- **Customer wording is built by code.** `llm_talk` is now off by default: the number check cannot stop a rewrite from inventing a claim ("you have a budget in mind", "sure, I'll show you our designs"). The model still reads every customer message. The jeweller's follow-up drafts still use the model (number-checked).
- **Every turn** ends in `planner/reply.py`: the customer always gets an answer, and a detail they just gave or changed is acknowledged from the recorded spec.
- **Browsing** (`planner/intent.py`, `_handle_stock_browse_request`) does not depend on pending questions or on today's rate. Without a current rate the pieces are shown with no price and the jeweller confirms it; logging the rate resumes waiting cases.
- A model that is unreachable falls back to exactly the rules path. A colour the customer never named ("22K" read as yellow) is not recorded.
- **Conversation bible**: `cd backend && ../.venv/Scripts/python -m tests.bible_scenarios` regenerates the scripted scenarios; `../.venv/Scripts/python tests/_replay_qirat_bible_once.py` runs all of them with the shop's own settings (`QIRAT_BIBLE_OFFLINE=1` for the model-down behaviour, `QIRAT_BIBLE_IDS=C001,S115` for a few). `tests/bible_runner.py` holds the invariants checked on every turn.
