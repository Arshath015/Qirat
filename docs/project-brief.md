# SpecVision Dubai: Custom Jewellery Order Agent

Nov 15, 2026 · @Arshath

## The idea

An agent that runs a jewellery shop's custom-order desk: the customer sends a photo or a description, and gets back a checked spec, the closest pieces in stock, a price at today's gold rate, a preview and a workshop-ready order.

- **Problem:** A custom order takes days of messages, a hand-made quote and guesswork about how the piece will look. This is an assumption. Confirm it with real jewellers in week 1.
- **User:** Sales staff at independent jewellers and small chains in Dubai. Their customers see the result.
- **Category:** Best Business AI Agent.
- **Why Dubai:** Foreign gold trade reached about Dh1 trillion in 2025, the Dubai Gold District has more than 1,000 retail traders, and growing jewellery and retail demand is one of six directions in the proposed Dubai Gold Strategy ([Gulf News, 8 Oct 2026](https://gulfnews.com/business/economy/dubai-moves-to-strengthen-global-gold-hub-role-as-trade-hits-dh1-trillion-1.500703485)). UAE jewellery demand value has fallen for 14 quarters in a row ([Khaleej Times, 30 Jul 2026](https://www.khaleejtimes.com/business/markets/uae-gold-market-jewellery-demand-drops-investment-buying-rises)), so shops need to convert more of the buyers they get.
- **What sets it apart:** Code computes every number, a jeweller approves before anything is sent, and the agent acts: it sends the quote, opens the workshop job and re-prices when gold moves.

## What the agent does

One request runs through eight steps, and the agent decides which step comes next.

1. **Intake.** The customer sends a photo, a text brief or both, in English or Arabic. Start with a web chat; add WhatsApp later.
2. **Read the spec.** OpenCV and the LLM turn the request into a structured spec: piece type, metal, karat, colour, stones, rough size. Every field carries a confidence score.
3. **Ask only what is missing.** The agent asks for low-confidence or absent fields, such as ring size, karat or budget.
4. **Match stock.** It scores the spec against the shop's inventory and shows the three closest pieces.
5. **Price.** Code builds the price: weight x today's gold rate for that karat, plus making charge, stones and 5% VAT. Each line names its source.
   - A piece in stock has a known weight, so it gets an exact price.
   - A new custom piece gets a price range, because weight guessed from a photo is not reliable. The jeweller confirms the weight.
6. **Preview.** The agent renders the customised piece and, where possible, a 3D model. Both are labelled as illustrations.
7. **Jeweller approval.** The jeweller edits or approves the quote. Low-confidence specs are flagged for a closer look.
8. **Act.** After approval the agent sends the quote PDF, opens a workshop job ticket with the spec and reference images, and sets a follow-up. If the gold rate moves past a set threshold before the customer accepts, it re-prices and drafts an update.

## How it is built

The LLM plans and talks, and plain code makes and checks every number.

&#91;embedded content: architecture · planner, 5 tools, 2 guards\]

The planner chooses tools and talks to people. The pricing code and the number check are the only places a number is made or let through.

- The LLM never writes a number. Code fills numbers into message templates.
- The number check blocks any outgoing message or PDF whose numbers differ from the pricing output.
- Nothing reaches the customer without jeweller approval.
- Every tool call is logged with its input, output and confidence, and shown in a trace view.
- The stack stays as it is: FastAPI, OpenCV, React, Three.js, ComfyUI/SDXL, with the LLM behind one swappable interface.

## What you reuse and what is new

Most parts already exist across your four projects; the agent layer on top is the new work.

| Source | Reuse | Work needed |
| --- | --- | --- |
| SpecVision AI | Spec extraction, inventory scoring, render pipeline, 3D GLB, confidence flags | Becomes the core. Wrap each part as a tool the planner can call. |
| Altossa Catalog Agent | The rule that the LLM never touches prices, the regression gates, source checks | Port the pattern to a jewellery price book and to the number check. |
| Design Intelligence Platform | Long-term memory across conversations | Use it for customer profiles: ring size, taste, past quotes. |
| Photo-to-CAD app | Photo to 2D drawing | Stretch goal. Pull the pipeline out of the PyQt app so a job ticket can attach a drawing. |

**New work:** planner loop and tool layer, jewellery pricing engine, approval screen, quote PDF, job ticket, gold-rate watcher, Arabic input and output, trace view, test set.

## Build plan

Seven weeks gets a working agent submitted by early January. The [official page](https://www.dubaichamberdigital.com/en/create-ai-agents) lists submission in January 2027 without a day, and sources disagree on whether registration closes in December or January, so register this week.

| Week | Dates | Build | Done when |
| --- | --- | --- | --- |
| 1 | 16 to 22 Nov | Register. Email the organisers. Talk to jewellers. Fix the demo scenario, the spec schema and the price-book schema. | The email is sent, you have notes from at least 3 jewellers, and both schemas are in the repo. |
| 2 | 23 to 29 Nov | Pricing engine, gold-rate log, number check, ported regression gates. | Tests pass on 30 hand-checked quotes. |
| 3 | 30 Nov to 6 Dec | Planner loop, tool wrappers around SpecVision, chat UI, clarifying questions. | One request runs from photo to priced matches with no manual step. |
| 4 | 7 to 13 Dec | Approval screen, quote PDF, job ticket, customer memory. | A jeweller can approve and the customer receives the PDF. |
| 5 | 14 to 20 Dec | Preview with a timeout fallback, rate watcher and re-pricing, Arabic. | A failed render never blocks a quote, and a rate change triggers a re-price. |
| 6 | 21 to 27 Dec | Test set of 50 requests, trace view, privacy pass. | You have measured figures for time to quote and number mismatches. |
| 7 | 28 Dec to 3 Jan | Demo video, pitch deck, submission. | Submitted, with the rest of January as buffer. |

The targets of 3 jewellers, 30 quotes and 50 requests are suggestions; adjust them to what you can reach.

## The 3-minute demo

The demo follows one customer request from photo to workshop order, with a jeweller approving in the middle.

1. **0:00 Problem.** One sentence: a custom order takes days, and the price moves with gold.
2. **0:15 Request.** Upload a ring photo and type, in Arabic or English: "Like this, in 18K rose gold, under AED 6,000."
3. **0:35 Spec.** The spec appears with confidence flags. The agent asks one question: ring size.
4. **1:00 Matches and price.** Three stock pieces appear with exact prices. Open one price to show each line and its source.
5. **1:30 Preview.** Show the custom render and spin the 3D model.
6. **1:50 Approval.** On a second screen the jeweller adjusts the making charge and approves. The quote PDF arrives and a job ticket opens.
7. **2:20 Gold moves.** Change the rate in the rate log. The agent re-prices and drafts a customer update.
8. **2:40 Proof.** Show the trace of every step and your measured results from the test set.

**Fallbacks:** pre-generate renders for the demo photo, keep a recorded run ready, and make sure the quote still goes out if the render times out. Finalists must show a fully working agent live on stage.

## Risks and checks

The two biggest risks are that global tools already cover parts of this, and that no jeweller has yet confirmed the problem.

| Risk | What to do |
| --- | --- |
| Existing tools cover parts of the chain: [Tashvi](https://tashvi.ai/ai-jewelry-design), [Crown Jewels](https://crownjewels.gold/), [GemQuote](https://www.gemquote.co/), [247CadControl](https://247cadcontrol.com/), [Diatech Studio](https://studio.diatech.ai/) | Pitch the full chain for Dubai: Arabic and English, the daily gold rate, checked numbers, jeweller approval, real actions. I found no Dubai-focused rival, which does not prove none exists. |
| No jeweller has confirmed the problem | Talk to jewellers in week 1. One pilot shop or a letter of intent is the strongest thing you can put in the pitch. |
| Weight guessed from a photo is unreliable | Exact prices only for stock pieces. Custom pieces get a range until the jeweller confirms the weight. |
| Image generation fails live | Timeout fallback, pre-generated renders, a recorded backup. |
| Customer photos and phone numbers are personal data | Ask consent, set a retention period, and keep the model endpoint swappable for a UAE-hosted one. The rules require entries to protect personal data. |
| Luxury retail is not a social-impact story | Aim for the Business category prize. |

Verify before you submit:

- [ ] Building on your own SpecVision code meets the rule that the agent is original and not taken from an existing repository
- [ ] IP and grant terms in the full Terms and Conditions
- [ ] The exact submission date and registration deadline
- [ ] A gold-rate source you are allowed to use: a licensed API, or a rate the shop enters each day
- [ ] Commercial-use licence for the image model and any add-ons
- [ ] One paid LLM key with enough rate limit, replacing the 12-key rotation
- [ ] Whether a team outside the UAE must set up in Dubai to receive the grant

## Claude Code kickoff prompt

Paste this into Claude Code inside the SpecVision repo to start week 2.

```text
You are working in my SpecVision repo (FastAPI, OpenCV, React, Three.js, Groq, ComfyUI/SDXL).
Goal: turn it into an agent that handles a custom jewellery order end to end for a Dubai jewellery shop.

First, read the repo and write PLAN.md: what exists, what you will reuse, what you will add.
Do not rewrite working modules. Wait for my approval before coding.

Build in this order, with tests at each step:
1. Pricing engine (pure Python, no LLM):
   price = weight_g x gold_rate[karat] + making_charge + stones + 5% VAT.
   Inputs come from a price_book table and a gold_rate_log table.
   Every output line carries the id of its source row.
   Stock pieces get an exact price. Custom pieces get a low-high range.
2. Number check: before any message or PDF goes out, compare every number in it
   to the pricing engine output. Block and log on mismatch.
3. Tools, each a typed function that wraps existing code where possible:
   extract_spec, ask_customer, match_inventory, get_gold_rate, price_quote,
   render_preview, request_approval, send_quote, create_job_ticket, watch_rate.
4. Planner loop: the LLM chooses the next tool from the current state.
   It never writes a number. Code injects numbers into message templates.
   Log every step to an audit table.
5. Jeweller approval screen (React): view spec, matches, price lines and preview;
   edit; approve or reject. Nothing is sent without approval.
6. Quote PDF, job ticket record, follow-up reminder, and a re-price when the
   gold rate moves more than a configurable threshold.
7. Arabic and English input and output.
8. Trace view: each tool call with its input, output and confidence.

Rules:
- render_preview has a timeout and never blocks a quote.
- Keep the LLM provider behind one interface so the endpoint can be swapped.
- Do not keep customer photos or phone numbers past a configurable retention period.
- Add a test set of sample requests and a script that reports time to quote
  and number mismatches.
```

## Sources

- [Create AI Agents Championship, official page](https://www.dubaichamberdigital.com/en/create-ai-agents)
- [Gulf News: Dubai gold trade and proposed Gold Strategy](https://gulfnews.com/business/economy/dubai-moves-to-strengthen-global-gold-hub-role-as-trade-hits-dh1-trillion-1.500703485)
- [Khaleej Times: jewellery demand, Q2 2026](https://www.khaleejtimes.com/business/markets/uae-gold-market-jewellery-demand-drops-investment-buying-rises)
