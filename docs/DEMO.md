# Qirat: demo script (about 5 minutes)

## Before you start
1. Stop the backend, delete `backend/var/dev.db`, then `python -m app.seed` (a clean database, today's gold rates).
2. Start the backend (`uvicorn app.api.main:create_app --factory --port 8000`) and the frontend (`npm run dev`).
3. Optional, for a dashboard that already looks like a working day: `python backend/scripts/demo_data.py`.
4. Open `http://127.0.0.1:5173/` in a browser. One window for the customer (the WhatsApp chat), one for the jeweller.

## The story
**"Customers ask for jewellery on WhatsApp. Today a person has to answer each one, check stock, work out gold, making charges and stones, and quote at a gold rate that changes every day. Qirat does the first 90% and a jeweller approves every price."**

### 1. The customer (the chat, 2 minutes)
- Open **Chat on WhatsApp**. Send a photo and write: *"Can you make something like this in 18K rose gold?"* Qirat says what it sees in the photo (metal colour, small stones) and asks only what it needs, one question at a time, with buttons.
- At the size question tap **Help me find my size**: match your ring on the screen to a bank card, get a size. (Or *I'll decide later*.)
- Answer the budget with a tap. Choose **Both**: the closest stock pieces appear with photos, karat, weight, stones and exact prices; if none is the karat or colour asked for, Qirat says so first.
- Pick **Custom quote**: Qirat reads everything back, including whether the budget is fixed, and only then prepares the quote.
- Try to confuse it: *"do you deliver to Abu Dhabi?"* (it says it cannot help with that and offers choices), *"9K and 18K please"* (two quotes side by side), switch to **عربي** (the same flow in Arabic).

### 2. The jeweller (the dashboard, 2 minutes)
- **Approvals**: the new quote. Open it. Point out:
  - **Fit to the customer's request**: budget against the quote ("over by AED 925, the customer says the budget is flexible") and every detail ticked or flagged. Nothing reaches the customer until you approve.
  - The customer's photo with **boxes** for the piece, metal colour, centre stone and each small stone.
  - The price lines: gold weight x today's rate, making charge, stones, VAT. The AI never writes a number; the pricing engine does.
  - **Edit and re-price** or **Use this piece** (a stock swap): the fit panel re-checks against what the customer originally asked.
- Approve. Back in the chat the quote card and the PDF arrive; tap **Accept this quote**.
- **Orders**: the accepted quote is now a workshop order. Move it to *In the workshop*, then *Ready*: the customer is told in the chat.
- **Stock**: add, edit, remove pieces and units; prices follow the gold rate. **Gold rate**: enter a new rate and open quotes re-price.

### 3. The close (30 seconds)
- *Every price is computed by code from the shop's own price book and today's gold rate, every message passes a number check, and a jeweller approves every quote. The AI handles the conversation; it never decides the money.*

## If something goes wrong on stage
- **White page**: Ctrl+Shift+R. If it persists, check that only one frontend server is running (`Get-Process node`).
- **The assistant is slow**: the wording uses a hosted model; on a bad connection set `QIRAT_PLANNER_USE_LLM=false` and `QIRAT_LLM_PROVIDER=fake` for template wording (instant, a little more formal).
- **Start over**: *Start a new request* in the chat (the **+** at the top), or reseed (step 1).
