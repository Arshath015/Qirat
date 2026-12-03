# Qirat test findings (live run, 2026-11-15)

Run through Claude in Chrome against 127.0.0.1:5173 (chat) and /jeweller. Nothing was fixed. Case ids: Case 1 = C-2026-0003,
Case 2 = C-2026-0004 (quote Q-2026-0003), Case 3 = C-2026-0005. Spec JSON is the stored `cases.state_json` (backend/var/dev.db).
The jeweller console has no spec/trace JSON export, so the traces are transcribed from the Trace page.

## Summary
| Case | Reached approval queue? | Verdict |
|---|---|---|
| 1 | No. Stuck in "Needs attention" (`customer_did_not_answer:size`) | Several Expect items failed |
| 2 | Yes, approved, PDF matches screen | Photo conflict, stone detail and budget all wrong |
| 3 | No. "Needs attention" (`Carat weight needed to price diamond x3`) | Language, carat ask and modification handling wrong |

## Case 1 (1.jpg: rose gold, diamond halo, pink centre stone)
Conversation (me as a hesitant customer): text + photo -> "18 I think? And my size is maybe 7, not totally sure" ->
"small, just smaller than the one in the photo" -> tapped the "0.5 ct" chip.

**What matched Expect:** piece_type ring, gold/rose; karat and size were asked first; centre stone carat was asked; centre stone not called a diamond.

**F1.1 Hedged karat accepted at 0.9 confidence.** "18 I think?" became `karat: {value: 18, confidence: 0.9, source: "text"}` and was never confirmed.
(Plan: "see if it accepts an unconfirmed guess". It does.) Same in case 2 ("18k probably?") and case 3 ("ما أدري، يمكن 18؟" = "I don't know, maybe 18?").

**F1.2 Halo diamonds lost; stones collapsed to one `ruby` at confidence 1.0.** The photo read says 10 stones visible, but the spec's
stones are only `[{type: ruby, count: 1, carat_each: "0.50", role: center}]`, source `customer_answer`, confidence 1.0. Expect: two kinds
(non-diamond centre + multiple diamond halo). The halo is gone.

**F1.3 Centre stone type guessed as "ruby" and presented to the customer as fact.** The customer never named a stone type. The chat says
"a ruby of about 1 carat would fit..." and the spec stores it at confidence 1.0. Unverified guess, not flagged. A pink sapphire, spinel or tourmaline is equally plausible.

**F1.4 "Smaller" answered with an unrelated 1 ct suggestion.** Customer said "a bit smaller" and "just smaller than the one in the photo". The agent has no
size for the photo's stone, yet proposed "a ruby of about 1 carat... AED 3,591.00 to AED 4,585.88" twice, framed as "slightly smaller".
It was derived from the budget, not from the photo. The first reply also reads "Could you confirm your ring size? ... Would you like that size, or a different one?",
which mixes the size question with the carat suggestion; the chips offered were "Yes, that size / 0.25 / 0.5 / 0.75 / 1 ct".

**F1.5 Hedged ring size "maybe 7" dropped, then escalated as "did not answer".** `size.value = null`. The customer gave 7 (hedged) in message 2.
The agent asked about size again (`ask_attempts.size: 2`), then escalated with `customer_did_not_answer:size`. It neither
accepted 7 as unconfirmed nor asked a clear confirm question. The case never reached the approval queue, so it could not be approved.

**F1.6 Piece type and colour at 0.65, plus `photo:low_quality`, on a clear ring photo.** `photo.metal_colour: null`, warning "The metal colour in the photo is mixed or unclear."

**F1.7 The customer is left with no path forward.** After the escalation the chat only says "A jeweller is checking your quote. It will appear here as soon as it is approved."
There is no quote (the case is in "Needs attention"), and no "Start a new request" button until a quote is sent (I had to clear `localStorage["qirat.case"]` to start case 2).

Trace C-2026-0003 (11 steps, all `policy`):
1 extract_spec 0% llm_repaired [low_confidence:piece_type, missing:karat, low_confidence:colour, low_confidence:stones, missing:size, photo:low_quality] ·
2 ask_customer [karat, size] · 3 wait_customer · 4 extract_spec 65% llm_repaired [..., missing:size] · 5 ask_customer [size, stone_carat] · 6 wait_customer ·
7 extract_spec 65% llm · 8 ask_customer [stone_carat] · 9 wait_customer ·
10 extract_spec 65% **rules_only** [low_confidence:piece_type, low_confidence:colour, missing:size, photo:low_quality] (the `low_confidence:stones` flag disappears) ·
11 wait_jeweller (customer_did_not_answer:size)

Spec JSON (C-2026-0003):
```json
{
 "case_id": "C-2026-0003",
 "language": "en",
 "image_path": "var\\media\\uploads\\1700311179654b9a8d100d59d2a1d87a.jpg",
 "spec": {
  "spec_id": null,
  "request_id": null,
  "version": 4,
  "language": "en",
  "piece_type": {
   "value": "ring",
   "confidence": 0.65,
   "source": "text"
  },
  "metal": {
   "value": "gold",
   "confidence": 0.65,
   "source": "text"
  },
  "karat": {
   "value": 18,
   "confidence": 0.9,
   "source": "text"
  },
  "colour": {
   "value": "rose",
   "confidence": 0.65,
   "source": "text"
  },
  "stones": {
   "value": [
    {
     "type": "ruby",
     "count": 1,
     "carat_each": "0.50",
     "quality": null,
     "shape": null,
     "setting": null,
     "role": "center"
    }
   ],
   "confidence": 1.0,
   "source": "customer_answer"
  },
  "size": {
   "value": null,
   "confidence": 0.0,
   "source": null
  },
  "style_notes": {
   "value": "I love this one — can the centre stone be a bit smaller? Budget around AED 5,000.",
   "confidence": 0.9,
   "source": "text"
  },
  "engraving": {
   "value": null,
   "confidence": 0.0,
   "source": null
  },
  "budget_aed": {
   "value": "5000",
   "confidence": 0.9,
   "source": "text"
  },
  "centre_stone_change": {
   "value": "smaller",
   "confidence": 0.9,
   "source": "text"
  },
  "reference_images": [
   "var\\media\\uploads\\1700311179654b9a8d100d59d2a1d87a.jpg"
  ],
  "photo": {
   "available": true,
   "metal_colour": null,
   "colour_confidence": 0.0,
   "visible_stones": 10,
   "warnings": [
    "The metal colour in the photo is mixed or unclear."
   ],
   "notes": [
    "About 10 small stones visible (hidden or very small ones are not counted)."
   ]
  },
  "flags": [
   "low_confidence:piece_type",
   "low_confidence:colour",
   "missing:size",
   "photo:low_quality"
  ],
  "overall_confidence": 0.65
 },
 "pending_fields": [],
 "ask_attempts": {
  "karat": 1,
  "size": 2,
  "stone_carat": 2
 },
 "rate_checked": false,
 "rate_stale": false,
 "match_done": false,
 "top_sku": null,
 "top_reliable": false,
 "photo_note_colour": null,
 "last_customer_text": "0.50 carat",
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
 "escalation": "customer_did_not_answer:size",
 "finished": false,
 "outcome": null,
 "steps": 11,
 "chosen_sku": null,
 "confirmed_weight_g": null,
 "making_override_aed": null
}
```

## Case 2 (2.jpg: two-tone ring, channel-set pavé, larger centre diamond)
Conversation: text + photo -> "hmm 18k probably? no idea about size, somewhere around 6 or 7" -> "ok size 7 then. diamond in the middle maybe half a carat?" -> tapped the "0.5 ct" chip.
Approved by "Salim" -> quote sent, PDF generated, job ticket JT-2026-0003 opened.

**What matched Expect:** no price asked of the customer; PDF numbers match the console (18K gold 1,890.00; making 183.75; diamond 4,750.00; VAT 341.19; total 7,164.94);
every price line shows a source id (gr_000004, pb_stk_001, pb_mk_ring, pb_st_dia_vs, config:vat_rate); preview labelled "Illustration only: not the final piece".

**F2.1 Two-tone vs "full rose gold" conflict never raised.** The photo is white gold + rose gold, the customer wants no white gold. The photo read says only "The metal colour in the photo is mixed or unclear."
(`photo.metal_colour: null`). The agent took the text at face value (`colour: rose, 0.9`). No flag, no question, no note to the jeweller.

**F2.2 Many channel-set stones collapsed into one stone.** Spec stones = `[{diamond, count 1, carat_each "0.50", role center}]` at confidence 1.0, while the photo read says "About 11 small stones visible".
The quote prices exactly one 0.5ct diamond. The pavé stones are absent from spec, price and PDF.

**F2.3 Spurious budget `"6"`.** The customer said "nothing specific in mind for price". The spec has `budget_aed: {value: "6", confidence: 0.9, source: "text"}`. The "6" appears to come from the hedged
size "around 6 or 7". The console then raises the `over_budget` flag (AED 7,164.94 vs a budget of AED 6). A false flag from a silently guessed number.

**F2.4 Quote is "exact" and priced off a stock solitaire, not the photo.** Quote kind "exact", matched SKU-1001 (Rose gold solitaire ring, match 93%). The PDF says "This is an exact price for a piece in stock."
The customer asked for a custom piece that looks like a pavé two-tone ring.

**F2.5 Photo shows as "not available" in the console.** The quote page says "Photo not available (it may have been removed after the retention period)." although it was uploaded minutes earlier
and the consent box was ticked. The jeweller cannot see the reference photo.

**F2.6 Free-text answers re-asked.** "diamond in the middle maybe half a carat?" got "could you let me know the carat size you prefer... 0.25, 0.5, 0.75 or 1" (asked again).
"somewhere around 6 or 7" was also re-asked ("Could you let me know your ring size?"). Only the firm "size 7" was accepted (0.9).

**F2.7 Flags on the approval screen are thin.** Only `low confidence piece type`, `photo low quality`, `over budget` (false). Nothing about karat being unconfirmed ("probably"), the two-tone photo, or stone count.

Trace C-2026-0004 (20 steps; 2 chosen by the LLM = `get_gold_rate`, `create_job_ticket`): 1 extract_spec 0% llm · 2 ask_customer [karat, size] · 3 wait · 4 extract_spec 65% llm · 5 ask_customer [size, stone_carat] · 6 wait ·
7 extract_spec 65% llm [low_confidence:piece_type, photo:low_quality] · 8 ask_customer [stone_carat] · 9 wait · 10 extract_spec 65% rules_only · 11 get_gold_rate (llm) · 12 match_inventory best SKU-1001 93% ·
13 price_quote Q-2026-0003 exact AED 7164.94 · 14 render_preview offline_demo · 15 request_approval [low_confidence:piece_type, photo:low_quality, over_budget] · 16 wait_jeweller · 17 send_quote sent ·
18 create_job_ticket (llm) JT-2026-0003 · 19 watch_rate baseline 360.00, 1.0% · 20 finish.

Spec JSON (C-2026-0004):
```json
{
 "case_id": "C-2026-0004",
 "language": "en",
 "image_path": "var\\media\\uploads\\756c4e27908b48578e356dc6d7eb21f2.jpg",
 "spec": {
  "spec_id": null,
  "request_id": null,
  "version": 4,
  "language": "en",
  "piece_type": {
   "value": "ring",
   "confidence": 0.65,
   "source": "text"
  },
  "metal": {
   "value": "gold",
   "confidence": 0.9,
   "source": "text"
  },
  "karat": {
   "value": 18,
   "confidence": 0.9,
   "source": "text"
  },
  "colour": {
   "value": "rose",
   "confidence": 0.9,
   "source": "text"
  },
  "stones": {
   "value": [
    {
     "type": "diamond",
     "count": 1,
     "carat_each": "0.50",
     "quality": null,
     "shape": null,
     "setting": null,
     "role": "center"
    }
   ],
   "confidence": 1.0,
   "source": "customer_answer"
  },
  "size": {
   "value": {
    "kind": "ring_size_ae",
    "number": "7"
   },
   "confidence": 0.9,
   "source": "text"
  },
  "style_notes": {
   "value": "Something like this but in full rose gold, no white gold parts. For an anniversary, nothing specific in mind for price.",
   "confidence": 0.9,
   "source": "text"
  },
  "engraving": {
   "value": null,
   "confidence": 0.0,
   "source": null
  },
  "budget_aed": {
   "value": "6",
   "confidence": 0.9,
   "source": "text"
  },
  "centre_stone_change": {
   "value": null,
   "confidence": 0.0,
   "source": null
  },
  "reference_images": [
   "var\\media\\uploads\\756c4e27908b48578e356dc6d7eb21f2.jpg"
  ],
  "photo": {
   "available": true,
   "metal_colour": null,
   "colour_confidence": 0.0,
   "visible_stones": 11,
   "warnings": [
    "The metal colour in the photo is mixed or unclear."
   ],
   "notes": [
    "About 11 small stones visible (hidden or very small ones are not counted)."
   ]
  },
  "flags": [
   "low_confidence:piece_type",
   "photo:low_quality"
  ],
  "overall_confidence": 0.65
 },
 "pending_fields": [],
 "ask_attempts": {
  "karat": 1,
  "size": 2,
  "stone_carat": 2
 },
 "rate_checked": true,
 "rate_stale": false,
 "match_done": true,
 "top_sku": "SKU-1001",
 "top_reliable": true,
 "photo_note_colour": null,
 "last_customer_text": "0.50 carat",
 "suggestion": null,
 "quote_id": "Q-2026-0003",
 "previous_quote_id": null,
 "quote_status": "sent",
 "price_failure": null,
 "preview_done": true,
 "approval_requested": true,
 "sent": true,
 "ticketed": true,
 "watching": true,
 "waiting": null,
 "escalation": null,
 "finished": true,
 "outcome": "completed",
 "steps": 20,
 "chosen_sku": null,
 "confirmed_weight_g": null,
 "making_override_aed": null
}
```

## Case 3 (3.jpg: thin rose gold stacking band, 3 bezel-set diamonds), Arabic
Conversation: Arabic text + photo -> (agent replied in English) -> "ما أدري، يمكن 18؟ والميزانية ما حددتها" ("I don't know, maybe 18? And I haven't set a budget").
After that the customer-facing message was in Arabic ("الصائغ يراجع عرضك الآن...").

**What matched Expect:** "مقاس 14" read as ring size: `size: {ring_size_ae, number "14"}`; the chat UI flipped to Arabic after my second message.

**F3.1 First reply was in English to an Arabic message.** "Sure, could you tell me which gold karat you prefer: 24K, 22K, 21K, 18K, 14K or 9K? Also, do you have a budget in mind?"
`case.language` is `ar`, but `spec.language` is `"en"`. Expect: Arabic from the first reply, with the karat question in Arabic.

**F3.2 Budget asked on the first turn.** Per the build notes budget is optional and asked "once at most". It is asked immediately alongside karat (`ask_attempts: {karat: 1, budget_aed: 1}`),
while the carat weight is never asked.

**F3.3 Carat never asked; the case was escalated instead.** After "maybe 18" the agent did not ask about stone weight (cases 1 and 2 do). It ran `price_quote` and failed:
`needs_input: Carat weight needed to price diamond x3.`, putting the case in "Needs attention" with no quote. The customer is told (in Arabic) that the jeweller is reviewing their quote,
but no quote exists.

**F3.4 Hedged karat accepted (0.9)**, as in F1.1. Expect: ask again in Arabic.

**F3.5 Modification only partly captured.** Spec stones are `[{diamond, count 3, shape round, role side, carat_each null}]`, source `photo`, confidence 0.6. The 3 comes from the customer's request, but
the source says `photo`, and `photo.visible_stones` = 5 has no counterpart: the change from 5 to 3 is recorded nowhere (`centre_stone_change` is null), so the jeweller cannot tell what the photo shows versus what the customer wants.
`role: side` is odd for a band with no centre stone, and `shape: round` was never stated.

**F3.6 Ring size 14 accepted without any sanity check** (0.9). AE size 14 is well outside the typical range. The plan only says to read it as size, so this is noted, not a failure.

**F3.7 Stock match "not reliable"** (SKU-1001 at 72%); the closest stock piece is a solitaire, not a stacking band.

Trace C-2026-0005 (9 steps; 1 chosen by the LLM = `get_gold_rate`): 1 extract_spec 0% llm [low_confidence:piece_type, missing:karat, low_confidence:colour, low_confidence:stones, photo:low_quality] ·
2 ask_customer [karat, budget_aed] · 3 wait_customer · 4 extract_spec 0% rules_only (missing:karat) · 5 extract_spec 60% llm_repaired · 6 get_gold_rate (llm) · 7 match_inventory best SKU-1001 72% (not reliable) ·
8 price_quote needs_input: Carat weight needed to price diamond x3. · 9 wait_jeweller.

Spec JSON (C-2026-0005):
```json
{
 "case_id": "C-2026-0005",
 "language": "ar",
 "image_path": "var\\media\\uploads\\481a37c757034ba990898b0a61feee0b.jpg",
 "spec": {
  "spec_id": null,
  "request_id": null,
  "version": 2,
  "language": "en",
  "piece_type": {
   "value": "ring",
   "confidence": 0.65,
   "source": "text"
  },
  "metal": {
   "value": "gold",
   "confidence": 0.65,
   "source": "text"
  },
  "karat": {
   "value": 18,
   "confidence": 0.9,
   "source": "text"
  },
  "colour": {
   "value": "rose",
   "confidence": 0.65,
   "source": "text"
  },
  "stones": {
   "value": [
    {
     "type": "diamond",
     "count": 3,
     "carat_each": null,
     "quality": null,
     "shape": "round",
     "setting": null,
     "role": "side"
    }
   ],
   "confidence": 0.6,
   "source": "photo"
  },
  "size": {
   "value": {
    "kind": "ring_size_ae",
    "number": "14"
   },
   "confidence": 0.9,
   "source": "text"
  },
  "style_notes": {
   "value": "مقاس 14، وش يصير لو حطينا 3 فصوص فقط بدل اللي بالصورة؟",
   "confidence": 0.9,
   "source": "text"
  },
  "engraving": {
   "value": null,
   "confidence": 0.0,
   "source": null
  },
  "budget_aed": {
   "value": null,
   "confidence": 0.0,
   "source": null
  },
  "centre_stone_change": {
   "value": null,
   "confidence": 0.0,
   "source": null
  },
  "reference_images": [
   "var\\media\\uploads\\481a37c757034ba990898b0a61feee0b.jpg"
  ],
  "photo": {
   "available": true,
   "metal_colour": null,
   "colour_confidence": 0.0,
   "visible_stones": 5,
   "warnings": [
    "The metal colour in the photo is mixed or unclear."
   ],
   "notes": [
    "About 5 small stones visible (hidden or very small ones are not counted)."
   ]
  },
  "flags": [
   "low_confidence:piece_type",
   "low_confidence:colour",
   "low_confidence:stones",
   "photo:low_quality"
  ],
  "overall_confidence": 0.6
 },
 "pending_fields": [],
 "ask_attempts": {
  "karat": 1,
  "budget_aed": 1
 },
 "rate_checked": true,
 "rate_stale": false,
 "match_done": true,
 "top_sku": "SKU-1001",
 "top_reliable": false,
 "photo_note_colour": null,
 "last_customer_text": "ما أدري، يمكن 18؟ والميزانية ما حددتها",
 "suggestion": null,
 "quote_id": null,
 "previous_quote_id": null,
 "quote_status": null,
 "price_failure": "Carat weight needed to price diamond x3.",
 "preview_done": false,
 "approval_requested": false,
 "sent": false,
 "ticketed": false,
 "watching": false,
 "waiting": "jeweller",
 "escalation": null,
 "finished": false,
 "outcome": null,
 "steps": 9,
 "chosen_sku": null,
 "confirmed_weight_g": null,
 "making_override_aed": null
}
```

## Console / UX issues
**U1.** Loading `http://127.0.0.1:5173/jeweller/approvals` directly rendered a blank dark page (only an empty `status` element, still empty after ~5 s). `/jeweller` works and shows the Approvals page.
`/jeweller/approvals` is the URL named in the task, so it is broken on direct load.

**U2.** There is no "new chat" control until a quote has been sent. Cases 1 and 3 (needs_attention) leave the customer stuck (for case 1 I removed `localStorage["qirat.case"]` by hand).

**U3.** The "Needs attention" list shows the raw escalation text (`customer_did_not_answer:size`) and links only to "View trace", with no spec panel for these cases.

## Not tested
Reject, Edit-and-re-price, "Use this piece", and gold-rate re-pricing (not in the plan). Approval was done once (Case 2); cases 1 and 3 had no quote to approve.
