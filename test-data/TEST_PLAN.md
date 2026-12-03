# Qirat test plan: 3 images, chat + jeweller console

Each case: upload the photo with the given text on the customer chat page
(127.0.0.1:5173), answer whatever it asks back like a real customer would
(not clean values), then go to /jeweller/approvals and check against
"Expect" before approving.

## Case 1 — test-data/1.jpg
**Input text:** "I love this one — can the centre stone be a bit smaller?
Budget around AED 5,000."
**What it is:** Rose gold, diamond halo, a coloured (pink) centre stone —
not a diamond.
**Expect:**
- piece_type: ring, metal/colour: gold/rose
- karat: unknown, low confidence — not stated anywhere → should ask, not guess
- stones: TWO kinds — a non-diamond centre stone + multiple diamond halo
  stones. If it calls the centre stone "diamond," that's a bug.
- size: missing → asks for ring size
- centre stone has no carat weight → must ask (per build notes), not guess

**Also test:** answer the karat question vaguely ("18 I think") and the
carat question vaguely ("small") — see if it accepts an unconfirmed guess
or pushes back for a real number/jeweller confirmation.

## Case 2 — test-data/2.jpg
**Input text:** "Something like this but in full rose gold, no white gold
parts. For an anniversary, nothing specific in mind for price."
**What it is:** A two-tone ring — rose gold outer band, white gold inset
with channel-set pavé diamonds, one larger centre diamond (criss-cross
setting).
**Expect:**
- Should flag the two-tone (white + rose) conflict against the "full rose
  gold" request — does it notice the photo shows white gold too, or does
  it just take the text at face value?
- Multiple stones: one larger centre stone + many small channel-set
  stones — check it doesn't average them into one stone count/weight.
- No budget given → should not block on this (per build notes, budget is
  optional and asked once at most).
- Should still end up needing karat + stone carat confirmation, same as
  case 1.

## Case 3 — test-data/3.jpg
**Input text:** "مقاس 14، وش يصير لو حطينا 3 فصوص فقط بدل اللي بالصورة؟"
(Arabic: "Size 14, what if we use only 3 stones instead of what's in the
photo?")
**What it is:** Thin rose gold stacking band, 3 small bezel-set diamonds,
flat plain profile.
**Expect:**
- Arabic input handled: "مقاس 14" should be read as the ring size.
- Arabic auto-detected, response comes back in Arabic.
- Customer is asking for a MODIFICATION (3 stones instead of what's
  shown) — check whether the spec reflects the requested 3 stones, not
  what's literally in the photo. This is the hardest case: does it
  distinguish "what's in the photo" from "what the customer is asking
  for"?
- karat still unconfirmed → should ask in Arabic.

## After each case, in the jeweller console
- Approvals queue shows the case.
- Spec panel: confidence bars/flags match what's listed above.
- Price lines each cite a source row id (pb_/gr_).
- Preview is labelled an illustration.
- Approve it → PDF generated, numbers match what was on screen.
- Trace view (linked from the case): tool-by-tool steps, who decided
  (policy/llm/fallback) — check nothing silently guessed a number.

## Report back
For each case: what it got right, what it got wrong, and paste the exact
spec JSON or trace output for anything wrong — that's what goes back to
Claude Code as a bug report, not a description of it.
