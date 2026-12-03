# Qirat test findings, run 2 (re-run after the 13 backend fixes), 2026-11-15

Same 3 cases, same photos, same hedged customer phrasing as run 1 (see FINDINGS.md). Nothing was fixed. Cases: Case 1 = C-2026-0001 (quote Q-2026-0001),
Case 2 = C-2026-0002 (quote Q-2026-0002), Case 3 = C-2026-0003. Spec JSON is the stored `cases.state_json` from `backend/var/dev.db`.
Where the scripted phrasing was exactly the same as run 1 I sent it verbatim; the new follow-up questions (confirmations, stone type, side-stone questions)
were answered as a hesitant customer would ("yes", "not sure, it's pink in the photo. maybe sapphire?", "yes diamonds, tiny ones, maybe 0.02?").

Setup note: the backend was NOT running when this run started (port 8000 refused). I started it from the repo with
`QIRAT_DATABASE_URL=sqlite:///./var/dev.db` (the DB that had the price book and gold rates). A first start without that variable used the default
`var/qirat.db`, which is empty (no gold rate, no price book); I deleted that empty file. `dev.db` had 0 cases at the start, so all case ids restarted at 0001.

## Scoreboard

| # | Check | Case 1 | Case 2 | Case 3 | Overall |
|---|---|---|---|---|---|
| 1 | Hedges not stored at high confidence | PASS | PARTIAL | PASS | **PARTIAL** |
| 2 | Photo side/halo/pavé stones survive (full array) | PASS | **FAIL** | n/a | **FAIL** |
| 3 | Unnamed stone type not self-confirmed at 1.0 | PASS | PASS | PASS | **PASS** |
| 4 | Photo metal colour real; two-tone conflict flagged | PASS | PASS | PASS | **PASS** |
| 5 | "6 or 7" not a budget | n/a | PASS | n/a | **PASS** |
| 6 | Case 3 asked carat before pricing; no "Carat weight needed" | n/a | n/a | **FAIL** | **FAIL** (different escalation) |
| 7 | Case 3 first reply in Arabic | n/a | n/a | PASS | **PASS** |
| 8 | Budget not asked on first turn with karat | PASS | PASS | PASS | **PASS** |
| 9 | 5-to-3 modification recorded as customer change | n/a | **FAIL** (false change recorded) | PASS | **PARTIAL** |
| 10 | Photo viewable in console minutes later | PASS | PASS | not tested (no quote page) | **PASS** |
| 11 | /jeweller/approvals loads on direct load | PASS | | | **PASS** |
| 12 | Visible "start new request"; readable Needs Attention + spec panel | PASS | | PASS | **PASS** |

Case outcomes: Case 1 reached the queue and was approved (estimate AED 2,541.00 to 3,535.88, PDF matches). Case 2 reached the queue (estimate AED 5,250.00 to 6,244.88)
but the quote is wrong (see F2-1); I did NOT approve it. Case 3 escalated to Needs Attention (no quote), so there was nothing to approve.

---

## Check-by-check detail

### 1. Hedges
- **Case 1 PASS.** "18 I think? And my size is maybe 7, not totally sure" produced "just to be sure, is it 18K gold? And is your size 7?" After "yes": `karat {18, 1.0, customer_answer}`, `size {7, 1.0, customer_answer}`.
  The stone type "maybe sapphire?" got "Could the centre stone be a sapphire, or is it a different stone?" (confirmed, not assumed).
- **Case 2 PARTIAL.** "hmm 18k probably?" got "Just to confirm, is it 18K gold? And could you let me know your ring size?" but my next message answered the size and carat and the karat confirm was never re-asked.
  End state: `karat {18, confidence 0.65, source "text", hedged false}` with flag `low_confidence:karat` (shown as an orange flag in the console). It is no longer high confidence, but it is neither asked again nor marked `hedged: true`
  (it was `hedged: true`, 0.5 mid-conversation, then lost the marker), and the unconfirmed 18K is priced (AED 1,440.00 to 2,340.00 gold line).
  "somewhere around 6 or 7" was not accepted as a size (good); "ok size 7 then" -> `size {7, 0.9, text}`. "maybe half a carat?" was confirmed back ("is the centre stone about 0.5 carat?") -> `carat_each "0.5"`, 1.0 customer_answer.
- **Case 3 PASS.** "ما أدري، يمكن 18؟" -> "هل هو ذهب عيار ١٨؟" (asked to confirm). My "نعم، ألماس" then counted as the confirmation: `karat {18, 1.0, customer_answer}` (the question had two parts, see F3-3).

### 2. Side/halo/pavé stones
- **Case 1 PASS.** `stones` now has two rows: `sapphire x1 0.50ct role center` and `diamond x12 role side`, with per-field `prov` (type: customer_answer 1.0; side count: photo 0.6).
  Console shows "side stones 12 x diamond 60% photo ⚑", the flags `photo side stones unconfirmed` and `photo side stones unpriced`, and a line "About 12 small stones visible in the reference photo are NOT included in this price".
  Remaining nit: the photo read says "About 10 small stones visible" while the spec says 12 and the stock-match text says "about 13 stones" (three different counts, see F1-3).
- **Case 2 FAIL.** The pavé stones collapsed to ONE side stone (see F2-1).
- Case 3: n/a (side-only; stones come from the customer's modification, see 9).

### 3. Stone type not self-confirmed
- Case 1: centre stone asked ("Could you tell me whether you prefer a diamond, ruby, sapphire, emerald or another type?"), only set after my answer: `type prov {1.0, customer_answer}`. No more "ruby" at 1.0.
- Case 2: `type` confirmed by "yes" (customer_answer). Case 3: type stays `unknown` (never confirmed, but see F3-1).

### 4. Photo metal colour and conflict
- `photo.metal_colour` is a real value in all 3 cases: Case 1 `rose` (tone_share rose 1.0), Case 2 `two_tone` (tones rose + white, share rose 0.62 / white 0.38), Case 3 `rose` (rose 0.76 / white 0.24).
- Case 2 console: flag `photo colour conflict` and the banner "Photo and request differ: The photo shows rose gold and white gold, but the customer asked for rose gold. Confirm which they want." The stock matches also say "Differs: the photo shows two metals".
- Not raised with the customer in chat (flag only); that may be intended.

### 5. "6 or 7" as budget
- PASS. Case 2 `budget_aed {value null, confidence 0.0}` and no `over_budget` flag (run 1 had `"6"` and a false over_budget flag).

### 6. Case 3 carat before pricing
- **FAIL.** The "Carat weight needed to price diamond x3" escalation is gone, but only because the case escalated earlier: `escalation: customer_did_not_answer:side_stone_type`, `ask_attempts {karat 2, side_stone_type 2}`, no carat question was ever asked, `price_quote` never ran. See F3-1.

### 7. Arabic first reply: PASS
"أهلاً، شكراً على الصورة، يبدو أن لون الذهب هو وردي، يرجى تأكيد ذلك. ما هو عيار الذهب ...؟ وما هو نوع الأحجام الـ٣ التي تريدها: ألماس أم حجر آخر؟" `case.language` and `spec.language` are both `ar`. The chat UI flips to RTL, header "متصل", button "بدء طلب جديد".

### 8. Budget not asked first: PASS
First replies: Case 1 asks karat + size; Case 2 asks karat + size; Case 3 asks karat + side stone type. Budget only came later (see F2-3 for a wording problem).

### 9. Modification recorded as a customer change
- **Case 3 PASS.** `stone_count_change {3, 0.9, customer_modification}`, stones `[{unknown, count 3, role side, prov.count {0.9, customer_modification}}]`, flag `customer_change:stone_count`. The console panel reads "3 side stones requested (the photo shows 5)". `photo.visible_stones: 5` is kept separately.
- **Case 2 FAIL.** The customer never asked for a different number of stones, but `stone_count_change {1, 0.65, customer_modification}` was recorded and shows "1 side stones requested (the photo shows 11)" (see F2-1).

### 10. Photo viewable later: PASS
Q-2026-0001 (photo uploaded 06:55) still shows "Customer's reference photo (visible to you only)." and the `<img>` loaded about 9 minutes later; Q-2026-0002 also loads. The "Photo not available" text is gone.
Not checked: the photo for Case 3 (no quote page, and the Needs Attention panel shows no photo).

### 11. /jeweller/approvals: PASS
Direct load and reload both render the Approvals page.

### 12. New-request control and Needs Attention: PASS
- "Start a new request" is in the chat header as soon as a case exists (and again after a quote is sent). I never touched localStorage. Also `بدء طلب جديد` in Arabic.
- Needs Attention (Case 3) now shows: "What happened: The customer was asked about the side stones' type and did not give a usable answer. What to do: Contact the customer, or fill the detail in yourself. Customer asked: <original Arabic text>" plus a spec table
  (piece type, metal, karat, colour, side stones, stone count change, size, style notes) and a "View trace" link.
- Nits: the spec table has no flags/confidence column, no photo, and no link to a case/quote page; "Contact the customer" has no contact detail on the card.

---

## Still wrong

### F2-1 (Case 2): 11 channel-set pavé stones became 1 side stone, recorded as a customer modification, and priced
Customer text and answers never asked for fewer stones. The photo read says "About 11 small stones visible". Spec ends with
`stones = [diamond x1 0.5ct center, diamond x1 0.02ct side]`, `stone_count_change {1, 0.65, customer_modification}`, flag `customer_change:stone_count`.
Console: "side stones 1 x diamond, 0.02 ct each" and "1 side stones requested (the photo shows 11)". The quote prices `diamond x1 0.02ct = 130.00` (total AED 5,250.00 to 6,244.88).
The garbled side-stone question (F2-2) shows the "1" came from the system, not the customer.
There is no `photo:side_stones_unconfirmed / unpriced` flag here (Case 1 has them), because the side stones are now "answered".
Checks 2 and 9 fail for this case.

### F2-2 (Case 2): side-stone questions are garbled and double
"Just to be sure, are the 1 stones diamond, or a different stone? What size should each of the 1 centre stone be, in carat? Small stones are often a few hundredths of a carat." then, after my hedged answer,
"Just to confirm, are the 1 stones diamond, or a different stone? Also, is each of the 1 stones about 0.02 carat?" (note "the 1 stones", "each of the 1 centre stone", and it asks "diamond or different?" again right after I said "yes diamonds").
The Yes/No chips appear twice, and the second row for carats ("0.01 ct ... 0.05 ct") is shown with the Yes/No row.

### F2-3 (Case 2): budget question contradicts the customer's message
After "nothing specific in mind for price" the agent says "I see you have a budget in mind. Could you let me know what it is?" Budget is correctly null, but the wording is wrong and it asks about budget even though the customer said they had none
(plan: budget is optional, asked at most once; it was asked once, `ask_attempts.budget_aed: 1`).

### F2-4 (Case 2): unconfirmed karat carried into an approval-ready quote
See check 1. `karat {18, 0.65, text, hedged false}`, flagged `low confidence karat`, never re-asked, priced as an exact 18K gold range.

### F3-1 (Case 3): "نعم، ألماس" ("yes, diamond") not understood; escalated as "did not answer" and carat never asked
Last customer message `"نعم، ألماس"` -> stones stay `[{type: "unknown", count 3, role side}]`, `confidence 0.0`, escalation `customer_did_not_answer:side_stone_type`.
Trace step 7 is `extract_spec ... method rules_only` (0.3 ms, no LLM) on that message; step 4 used `llm_fallback_model`. The rules path does not read "ألماس" as diamond.
The case went to the jeweller after 2 asks without ever asking the carat of the 3 stones (so check 6 fails).
The customer is told "الصائغ يراجع عرضك الآن..." (the jeweller is reviewing your quote) but there is no quote.

### F3-2 (Case 3): `overall_confidence 0.0` and `stones.confidence 0.0, source "text"`
Not a number in a customer message, but the Needs Attention card cannot show why stones are unconfirmed (no flag column).

### F3-3 (Case 3): double-barrelled questions
Both Arabic questions combine karat confirmation with the side-stone type ("هل هو ذهب عيار ١٨؟ وما هي نوع الأحجام الـ٣ ..."). My single "نعم، ألماس" answered both; with a plain "نعم" or a single "ألماس" it is unclear which question it answers.
Also the chips are mixed: the karat row (٢٤ ... ٩) and the stone row (ألماس / ياقوت / سفير / زمرد / لؤلؤ) show together, and the Arabic chips use Arabic-Indic digits (the typed answer used "18").
Ring size 14 is accepted as a size with no sanity check, same as run 1 (`size {ring_size_ae "14", 0.9, text}`), nothing flagged.

### F1-1 (Case 1): "smaller" answered with a bigger number
"small, just smaller than the one in the photo" -> "Based on your budget of AED 5,000, a sapphire around 1.25 carat would work, costing roughly AED 3,801.00 to AED 4,795.88." (this is the same behaviour as run 1, which proposed 1 ct.)
The photo's stone size is unknown; a smaller stone is proposed from the budget. The chips also carry a standalone "Yes, that size" even though the message ends "Does that size suit you, or would you prefer another?".

### F1-2 (Case 1): stray "AED 5,000" appended to a question
"Could you tell me whether you prefer a diamond, ruby, sapphire, emerald or another type? AED 5,000". The budget figure is tacked on after the question mark (looks like a template placeholder left over).

### F1-3 (Case 1): three different stone counts
The photo read says "About 10 small stones visible", the spec has `diamond x12 side`, and the stock match says "the request has about 13 stones". The price note says "About 12 small stones ... NOT included in this price".

### F1-4 (Case 1): the sent PDF does not mention the 12 unpriced side stones
The PDF (estimate AED 2,541.00 to 3,535.88, matches the screen) has only gold, making, sapphire x1, VAT lines and "This is an estimate. The final weight and price are confirmed by our jeweller." The "NOT included" note exists only on the console page, so the customer sees a quote for a piece without its halo.

### F-UI-1: duplicate chip rows
After several questions the chip area shows "Yes / No" twice (Case 1 after "is it 18K gold? And is your size 7?", Case 2 after the centre-stone confirmation).

### F-UI-2: piece type / colour / metal flagged low confidence although the photo is clear
Case 1 console: "piece type 65% text ⚑", "metal 65% text ⚑", "colour 65% text ⚑" (source says "text" though the metal colour came from the photo read). Unchanged from run 1.

---

## Exact spec JSON

Case 1 (C-2026-0001), approved:
```json
{
 "case_id": "C-2026-0001",
 "language": "en",
 "image_path": "var/media/uploads/cc38ad6d3edf46bcacb5baecf2aae0eb.jpg",
 "spec": {
  "spec_id": null,
  "request_id": null,
  "version": 6,
  "language": "en",
  "piece_type": {
   "value": "ring",
   "confidence": 0.65,
   "source": "text",
   "hedged": false
  },
  "metal": {
   "value": "gold",
   "confidence": 0.65,
   "source": "text",
   "hedged": false
  },
  "karat": {
   "value": 18,
   "confidence": 1.0,
   "source": "customer_answer",
   "hedged": false
  },
  "colour": {
   "value": "rose",
   "confidence": 0.65,
   "source": "text",
   "hedged": false
  },
  "stones": {
   "value": [
    {
     "type": "sapphire",
     "count": 1,
     "carat_each": "0.50",
     "quality": null,
     "shape": "cushion",
     "setting": null,
     "role": "center",
     "prov": {
      "count": {
       "confidence": 0.6,
       "source": "photo",
       "hedged": false
      },
      "type": {
       "confidence": 1.0,
       "source": "customer_answer",
       "hedged": false
      },
      "carat": {
       "confidence": 1.0,
       "source": "customer_answer",
       "hedged": false
      }
     }
    },
    {
     "type": "diamond",
     "count": 12,
     "carat_each": null,
     "quality": null,
     "shape": "round",
     "setting": null,
     "role": "side",
     "prov": {
      "type": {
       "confidence": 0.6,
       "source": "photo",
       "hedged": false
      },
      "count": {
       "confidence": 0.6,
       "source": "photo",
       "hedged": false
      }
     }
    }
   ],
   "confidence": 1.0,
   "source": "customer_answer",
   "hedged": false
  },
  "size": {
   "value": {
    "kind": "ring_size_ae",
    "number": "7"
   },
   "confidence": 1.0,
   "source": "customer_answer",
   "hedged": false
  },
  "style_notes": {
   "value": "I love this one — can the centre stone be a bit smaller? Budget around AED 5,000.",
   "confidence": 0.9,
   "source": "text",
   "hedged": false
  },
  "engraving": {
   "value": null,
   "confidence": 0.0,
   "source": null,
   "hedged": false
  },
  "budget_aed": {
   "value": "5000",
   "confidence": 0.9,
   "source": "text",
   "hedged": false
  },
  "centre_stone_change": {
   "value": "smaller",
   "confidence": 0.9,
   "source": "text",
   "hedged": false
  },
  "stone_count_change": {
   "value": null,
   "confidence": 0.0,
   "source": null,
   "hedged": false
  },
  "reference_images": [
   "var/media/uploads/cc38ad6d3edf46bcacb5baecf2aae0eb.jpg"
  ],
  "photo": {
   "available": true,
   "metal_colour": "rose",
   "colour_confidence": 0.6,
   "tones": [
    "rose"
   ],
   "tone_share": {
    "rose": 1.0,
    "yellow": 0.0,
    "white": 0.0
   },
   "visible_stones": 10,
   "warnings": [],
   "notes": [
    "The metal looks like rose gold (lighting can change this; please confirm).",
    "About 10 small stones visible (hidden or very small ones are not counted)."
   ]
  },
  "flags": [
   "low_confidence:piece_type",
   "low_confidence:colour",
   "photo:side_stones_unconfirmed"
  ],
  "overall_confidence": 0.65
 },
 "pending_fields": [],
 "confirming": [],
 "ask_attempts": {
  "karat": 2,
  "size": 2,
  "stone_type": 2,
  "stone_carat": 1
 },
 "rate_checked": true,
 "rate_stale": false,
 "match_done": true,
 "top_sku": "SKU-1001",
 "top_reliable": false,
 "photo_note_colour": null,
 "last_customer_text": "0.50 carat",
 "suggestion": null,
 "quote_id": "Q-2026-0001",
 "previous_quote_id": null,
 "quote_status": "pending_approval",
 "price_failure": null,
 "preview_done": true,
 "approval_requested": true,
 "sent": false,
 "ticketed": false,
 "watching": false,
 "waiting": "jeweller",
 "escalation": null,
 "finished": false,
 "outcome": null,
 "steps": 22,
 "chosen_sku": null,
 "confirmed_weight_g": null,
 "making_override_aed": null
}
```

Case 2 (C-2026-0002), quote Q-2026-0002 left pending (wrong quote, see F2-1):
```json
{
 "case_id": "C-2026-0002",
 "language": "en",
 "image_path": "var/media/uploads/1eaf7b07886b46508ea01db63262d0eb.jpg",
 "spec": {
  "spec_id": null,
  "request_id": null,
  "version": 7,
  "language": "en",
  "piece_type": {
   "value": "ring",
   "confidence": 0.65,
   "source": "text",
   "hedged": false
  },
  "metal": {
   "value": "gold",
   "confidence": 0.9,
   "source": "text",
   "hedged": false
  },
  "karat": {
   "value": 18,
   "confidence": 0.65,
   "source": "text",
   "hedged": false
  },
  "colour": {
   "value": "rose",
   "confidence": 0.9,
   "source": "text",
   "hedged": false
  },
  "stones": {
   "value": [
    {
     "type": "diamond",
     "count": 1,
     "carat_each": "0.5",
     "quality": null,
     "shape": "round",
     "setting": null,
     "role": "center",
     "prov": {
      "type": {
       "confidence": 1.0,
       "source": "customer_answer",
       "hedged": false
      },
      "count": {
       "confidence": 0.9,
       "source": "text",
       "hedged": false
      },
      "carat": {
       "confidence": 1.0,
       "source": "customer_answer",
       "hedged": false
      }
     }
    },
    {
     "type": "diamond",
     "count": 1,
     "carat_each": "0.02",
     "quality": null,
     "shape": "round",
     "setting": null,
     "role": "side",
     "prov": {
      "type": {
       "confidence": 1.0,
       "source": "customer_answer",
       "hedged": false
      },
      "count": {
       "confidence": 0.65,
       "source": "customer_modification",
       "hedged": false
      },
      "carat": {
       "confidence": 1.0,
       "source": "customer_answer",
       "hedged": false
      }
     }
    }
   ],
   "confidence": 1.0,
   "source": "customer_answer",
   "hedged": false
  },
  "size": {
   "value": {
    "kind": "ring_size_ae",
    "number": "7"
   },
   "confidence": 0.9,
   "source": "text",
   "hedged": false
  },
  "style_notes": {
   "value": "Something like this but in full rose gold, no white gold parts. For an anniversary, nothing specific in mind for price.",
   "confidence": 0.9,
   "source": "text",
   "hedged": false
  },
  "engraving": {
   "value": null,
   "confidence": 0.0,
   "source": null,
   "hedged": false
  },
  "budget_aed": {
   "value": null,
   "confidence": 0.0,
   "source": null,
   "hedged": false
  },
  "centre_stone_change": {
   "value": null,
   "confidence": 0.0,
   "source": null,
   "hedged": false
  },
  "stone_count_change": {
   "value": 1,
   "confidence": 0.65,
   "source": "customer_modification",
   "hedged": false
  },
  "reference_images": [
   "var/media/uploads/1eaf7b07886b46508ea01db63262d0eb.jpg"
  ],
  "photo": {
   "available": true,
   "metal_colour": "two_tone",
   "colour_confidence": 0.6,
   "tones": [
    "rose",
    "white"
   ],
   "tone_share": {
    "rose": 0.62,
    "yellow": 0.0,
    "white": 0.38
   },
   "visible_stones": 11,
   "warnings": [],
   "notes": [
    "The metal looks two-tone: rose gold together with white-gold parts. Please confirm.",
    "About 11 small stones visible (hidden or very small ones are not counted)."
   ]
  },
  "flags": [
   "low_confidence:piece_type",
   "low_confidence:karat",
   "customer_change:stone_count",
   "photo:colour_conflict"
  ],
  "overall_confidence": 0.65
 },
 "pending_fields": [],
 "confirming": [],
 "ask_attempts": {
  "karat": 2,
  "size": 2,
  "stone_type": 1,
  "stone_carat": 1,
  "budget_aed": 1,
  "side_stone_type": 2,
  "side_stone_carat": 2
 },
 "rate_checked": true,
 "rate_stale": false,
 "match_done": true,
 "top_sku": "SKU-1001",
 "top_reliable": false,
 "photo_note_colour": null,
 "last_customer_text": "yes",
 "suggestion": null,
 "quote_id": "Q-2026-0002",
 "previous_quote_id": null,
 "quote_status": "pending_approval",
 "price_failure": null,
 "preview_done": true,
 "approval_requested": true,
 "sent": false,
 "ticketed": false,
 "watching": false,
 "waiting": "jeweller",
 "escalation": null,
 "finished": false,
 "outcome": null,
 "steps": 25,
 "chosen_sku": null,
 "confirmed_weight_g": null,
 "making_override_aed": null
}
```

Case 3 (C-2026-0003), escalated (customer_did_not_answer:side_stone_type):
```json
{
 "case_id": "C-2026-0003",
 "language": "ar",
 "image_path": "var/media/uploads/32fdf88d34734eb689920ba834065dbf.jpg",
 "spec": {
  "spec_id": null,
  "request_id": null,
  "version": 3,
  "language": "ar",
  "piece_type": {
   "value": "ring",
   "confidence": 0.65,
   "source": "text",
   "hedged": false
  },
  "metal": {
   "value": "gold",
   "confidence": 0.65,
   "source": "text",
   "hedged": false
  },
  "karat": {
   "value": 18,
   "confidence": 1.0,
   "source": "customer_answer",
   "hedged": false
  },
  "colour": {
   "value": "rose",
   "confidence": 0.65,
   "source": "text",
   "hedged": false
  },
  "stones": {
   "value": [
    {
     "type": "unknown",
     "count": 3,
     "carat_each": null,
     "quality": null,
     "shape": null,
     "setting": null,
     "role": "side",
     "prov": {
      "count": {
       "confidence": 0.9,
       "source": "customer_modification",
       "hedged": false
      }
     }
    }
   ],
   "confidence": 0.0,
   "source": "text",
   "hedged": false
  },
  "size": {
   "value": {
    "kind": "ring_size_ae",
    "number": "14"
   },
   "confidence": 0.9,
   "source": "text",
   "hedged": false
  },
  "style_notes": {
   "value": "مقاس 14، وش يصير لو حطينا 3 فصوص فقط بدل اللي بالصورة؟",
   "confidence": 0.9,
   "source": "text",
   "hedged": false
  },
  "engraving": {
   "value": null,
   "confidence": 0.0,
   "source": null,
   "hedged": false
  },
  "budget_aed": {
   "value": null,
   "confidence": 0.0,
   "source": null,
   "hedged": false
  },
  "centre_stone_change": {
   "value": null,
   "confidence": 0.0,
   "source": null,
   "hedged": false
  },
  "stone_count_change": {
   "value": 3,
   "confidence": 0.9,
   "source": "customer_modification",
   "hedged": false
  },
  "reference_images": [
   "var/media/uploads/32fdf88d34734eb689920ba834065dbf.jpg"
  ],
  "photo": {
   "available": true,
   "metal_colour": "rose",
   "colour_confidence": 0.6,
   "tones": [
    "rose"
   ],
   "tone_share": {
    "rose": 0.76,
    "yellow": 0.0,
    "white": 0.24
   },
   "visible_stones": 5,
   "warnings": [],
   "notes": [
    "The metal looks like rose gold (lighting can change this; please confirm).",
    "About 5 small stones visible (hidden or very small ones are not counted)."
   ]
  },
  "flags": [
   "low_confidence:piece_type",
   "low_confidence:colour",
   "low_confidence:stones",
   "customer_change:stone_count"
  ],
  "overall_confidence": 0.0
 },
 "pending_fields": [],
 "confirming": [],
 "ask_attempts": {
  "karat": 2,
  "side_stone_type": 2
 },
 "rate_checked": false,
 "rate_stale": false,
 "match_done": false,
 "top_sku": null,
 "top_reliable": false,
 "photo_note_colour": null,
 "last_customer_text": "نعم، ألماس",
 "suggestion": null,
 "quote_id": null,
 "previous_quote_id": null,
 "quote_status": null,
 "price_failure": null,
 "preview_done": false,
 "approval_requested": false,
 "sent": false,
 "ticketed": false,
 "watching": false,
 "waiting": "jeweller",
 "escalation": "customer_did_not_answer:side_stone_type",
 "finished": false,
 "outcome": null,
 "steps": 8,
 "chosen_sku": null,
 "confirmed_weight_g": null,
 "making_override_aed": null
}
```

## Traces (transcribed)

Case 3 / C-2026-0003 (8 steps, all `policy`): 1 extract_spec 0% llm [low_confidence:piece_type, missing:karat, low_confidence:colour, low_confidence:stones, customer_change:stone_count] ·
2 ask_customer [karat, side_stone_type] · 3 wait_customer · 4 extract_spec 0% **llm_fallback_model** [..., unconfirmed:karat, customer_change:stone_count] · 5 ask_customer [karat, side_stone_type] · 6 wait_customer ·
7 extract_spec 0% **rules_only** [low_confidence:piece_type, low_confidence:colour, low_confidence:stones, customer_change:stone_count] · 8 wait_jeweller (customer_did_not_answer:side_stone_type).

## Not tested this run
Approving Case 2 (left pending on purpose because its stones/price are wrong), Reject, Edit-and-re-price, "Use this piece", gold-rate re-pricing, Case 3 photo in the console.
