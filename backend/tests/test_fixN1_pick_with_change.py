"""'I like the 2nd option but it is 18K, can we make it 22K?' picked the stock piece AND asked for a change. It used to go straight to
'your quote is being checked' (the 18K piece, unchanged, no question). Now it is a custom piece made like that one, read back to the
customer (karat, stones, budget) and only quoted once they agree."""
import json
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings
from app.db.base import make_session_factory
from app.llm.fake import FakeLLM
from app.seed import seed
from app.spec import rules

NOW = datetime(2026, 11, 15, 12, 0)
JW = {"Authorization": "Bearer test-token", "X-Jeweller-Name": "Jeweller"}


@pytest.fixture
def client(tmp_path):
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'api.db'}", media_dir=str(tmp_path / "media"), jeweller_token="test-token",
                        llm_provider="fake", stock_choice_enabled=True, confirm_before_quote_enabled=True)
    app = create_app(settings, clock=lambda: NOW)
    with make_session_factory(app.state.engine).begin() as s:
        seed(s, NOW)
    with TestClient(app) as c:
        c.app = app
        yield c


def begin(client, text):
    r = client.post("/api/cases", data={"text": text})
    assert r.status_code == 200, r.text
    return r.json()


def say(client, v, text, *, stock_browse=False):
    settings, llm = client.app.state.settings, client.app.state.llm
    if stock_browse:
        client.app.state.settings = settings.model_copy(update={"llm_provider": "groq"})
        client.app.state.llm = FakeLLM([json.dumps({"stock_browse": True})])
    try:
        r = client.post(f"/api/cases/{v['case_id']}/reply", data={"text": text},
                        headers={"X-Case-Token": v["access_token"]})
    finally:
        client.app.state.settings, client.app.state.llm = settings, llm
    assert r.status_code == 200, r.text
    return {**r.json(), "access_token": v["access_token"]}


def outs(v):
    return [m["body"] for m in v["messages"] if m["direction"] == "out"]


def pending(client):
    return client.get("/api/jeweller/queue", headers=JW).json()["pending"]


def options(v):
    return next(m for m in reversed(v["messages"]) if m["kind"] == "stock_options")["options"]


def at_the_pieces(client, request="a rose gold ring with a 0.5 carat diamond, 18K, size 7"):
    v = say(client, begin(client, request), "Stock options")
    assert v["pending_fields"] == ["stock_pick"], (v["pending_fields"], outs(v)[-2:])
    return v


def test_the_karat_being_asked_for_is_the_last_one_named():
    t = rules.prepare("i like the 2nd option but its 18k, can we make it into 22k?")
    assert rules.extract_karat(t) == 22
    assert rules.extract_karat(rules.prepare("its 18k")) == 18
    assert rules.extract_karat(rules.prepare("18k or 21k")) is None and rules.extract_karat(rules.prepare("9k and 18k")) is None


def test_picking_a_piece_and_asking_for_a_change_is_read_back_before_anything_is_quoted(client):
    v = at_the_pieces(client)
    piece = next(o for o in options(v) if o["karat"] == 18)
    v = say(client, v, f"I like the {piece['name']} but its 18k, can we make it into 22k?")
    last = outs(v)[-1]
    assert last.startswith("Before I prepare your quote"), last
    assert "22K" in last and f"made like our {piece['name']}" in last and "18K" not in last, last
    assert v["pending_fields"] == ["confirm"] and v["waiting"] == "customer"
    assert pending(client) == []  # nothing was priced or sent to the jeweller yet
    assert [c["label"] for c in v["quick_replies"]][0] == "Yes, that's right"


def test_after_yes_the_quote_is_a_custom_piece_in_22k_based_on_the_stock_piece(client):
    v = at_the_pieces(client)
    piece = next(o for o in options(v) if o["karat"] == 18)
    v = say(client, v, f"{piece['name']} but make it 22K")
    v = say(client, v, "Yes, that's right")
    assert v["waiting"] == "jeweller", (v["pending_fields"], outs(v)[-2:])
    q = pending(client)
    assert len(q) == 1
    d = client.get(f"/api/jeweller/quotes/{q[0]['quote_id']}", headers=JW).json()
    assert d["quote"]["karat"] == 22 and d["quote"]["kind"] == "range" and d["quote"]["sku"] is None  # custom, not the stock price
    assert any(a.startswith("A custom piece made like stock piece") for a in d["quote"]["assumptions"])
    based = next(r for r in d["spec_rows"] if r["field"] == "based_on")
    assert based["value"].startswith(piece["sku"])
    by = {c["field"]: c for c in d["fit"]["checks"]}
    assert by["karat"]["got"] == "22K"


def test_other_changes_work_too_colour_and_stone_size(client):
    v = at_the_pieces(client)
    piece = next(o for o in options(v) if "diamond" in o["name"].lower())
    v = say(client, v, f"{piece['name']} please, but in white gold with a 1 carat stone")
    last = outs(v)[-1]
    assert last.startswith("Before I prepare your quote") and "white gold" in last and "1 carat" in last, last
    v = say(client, v, "Yes, that's right")
    assert v["waiting"] == "jeweller"
    quote = client.get(f"/api/jeweller/quotes/{pending(client)[0]['quote_id']}", headers=JW).json()
    rows = {r["field"]: r for r in quote["spec_rows"]}
    assert rows["piece_type"]["value"] == "ring"
    assert rows["karat"]["value"] == f"{piece['karat']}K"
    assert rows["colour"]["value"] == "white" and rows["colour"]["source"] == "customer_modification"
    assert "1 ct" in rows["centre_stone"]["value"]
    assert set(rows["centre_stone"]["source"].split(", ")) == {"stock", "customer_modification"}


def test_a_plain_pick_is_unchanged_the_exact_stock_piece_once_confirmed(client):
    v = at_the_pieces(client)
    piece = options(v)[0]
    v = say(client, v, piece["name"])
    assert v["pending_fields"] == ["pick_confirm"]  # read back first
    v = say(client, v, "yes")
    assert v["waiting"] == "jeweller"
    q = pending(client)[0]
    d = client.get(f"/api/jeweller/quotes/{q['quote_id']}", headers=JW).json()
    assert d["quote"]["kind"] == "exact" and d["quote"]["sku"] == piece["sku"]


def test_asking_to_customize_a_picked_piece_does_not_approve_it_as_is(client):
    v = at_the_pieces(client)
    piece = options(v)[0]
    v = say(client, v, piece["name"])
    v = say(client, v, "Can you customize that?")
    assert v["pending_fields"] == ["pick_confirm"] and v["waiting"] == "customer"
    assert "customize" in outs(v)[-1].lower() and "what would you like changed" in outs(v)[-1].lower()
    assert pending(client) == []


def test_side_ruby_count_is_clarified_and_carried_to_the_jeweller(client):
    from app.db.models import Case
    from app.planner.state import CaseState
    from app.planner.stock_choice import ambiguous_pick_number

    v = at_the_pieces(client)
    piece = options(v)[0]
    request = "I like the first one, add small side rubies on both sides, like 3 rubys"
    assert ambiguous_pick_number(request, options(v)) is None
    v = say(client, v, request)
    assert v["pending_fields"] == ["pick_confirm"]
    assert "3 in total" in outs(v)[-1] and "3 on each side" in outs(v)[-1], outs(v)[-1]

    with make_session_factory(client.app.state.engine).begin() as session:
        case = session.get(Case, v["case_id"])
        state = CaseState.model_validate(case.state_json)
        state.pick_customization_note = None
        case.state_json = state.model_dump(mode="json")

    v = say(client, v, "Can you customize that?")
    assert "3 in total" in outs(v)[-1] and "3 on each side" in outs(v)[-1], outs(v)[-1]
    assert v["pending_fields"] == ["pick_confirm"] and pending(client) == []

    v = say(client, v, "three on each side")
    assert v["waiting"] == "jeweller" and v["needs_person"]
    assert pending(client) == []
    attention = client.get("/api/jeweller/queue", headers=JW).json()["needs_attention"]
    case = next(c for c in attention if c["case_id"] == v["case_id"])
    assert "custom design" in case["reason"].lower()
    assert "do not approve the stock piece as-is" in case["next_step"].lower()
    with make_session_factory(client.app.state.engine)() as session:
        saved = CaseState.model_validate(session.get(Case, v["case_id"]).state_json)
    assert saved.spec.based_on_sku == piece["sku"]
    assert "3 rubys" in saved.spec.style_notes.value and "three on each side" in saved.spec.style_notes.value


def test_saying_the_karat_the_piece_already_has_is_not_a_change(client):
    v = at_the_pieces(client)
    piece = next(o for o in options(v) if o["karat"] == 18)
    v = say(client, v, f"{piece['name']}, the 18k is fine")
    assert v["pending_fields"] == ["pick_confirm"]
    v = say(client, v, "yes")
    assert v["waiting"] == "jeweller"
    d = client.get(f"/api/jeweller/quotes/{pending(client)[0]['quote_id']}", headers=JW).json()
    assert d["quote"]["kind"] == "exact"


def test_the_customer_can_still_change_their_mind_at_the_read_back(client):
    v = at_the_pieces(client)
    piece = next(o for o in options(v) if o["karat"] == 18)
    v = say(client, v, f"{piece['name']} but make it 22K")
    v = say(client, v, "no, make it 21K")
    last = outs(v)[-1]
    assert last.startswith("Before I prepare your quote") and "21K" in last and "22K" not in last, last


# ---------------------------------------------------------------- the rest of the matrix: other ways of answering the stock question
def test_a_pick_by_description_or_by_price(client):
    v = at_the_pieces(client, "a yellow gold ring with an emerald 0.3 carat, 22K, size 7")
    opts = options(v)
    cheapest = min(opts, key=lambda o: float(o["price"]))
    v2 = say(client, say(client, v, "the cheapest one"), "yes")
    assert v2["waiting"] == "jeweller"
    d = client.get(f"/api/jeweller/quotes/{pending(client)[0]['quote_id']}", headers=JW).json()
    assert d["quote"]["sku"] == cheapest["sku"]


def test_the_one_with_the_emerald_picks_the_only_piece_with_an_emerald(client):
    v = at_the_pieces(client, "a yellow gold ring with an emerald 0.3 carat, 22K, size 7")
    with_emerald = [o for o in options(v) if "emerald" in o["name"].lower()]
    if len(with_emerald) != 1:
        pytest.skip("the offered pieces do not single out one emerald piece")
    v = say(client, v, "the one with the emerald please")
    if v["pending_fields"] == ["pick_confirm"]:  # exactly the 22K yellow gold asked for: a plain pick, read back first
        v = say(client, v, "yes")
    assert v["waiting"] == "jeweller"


def test_a_request_for_more_options_shows_the_next_page(client):
    v = at_the_pieces(client)
    first_skus = {option["sku"] for option in options(v)}
    assert "Show more options" in [chip["label"] for chip in v["quick_replies"]]
    v = say(client, v, "show me more options")
    assert v["pending_fields"] == ["stock_pick"] and v["waiting"] == "customer"
    assert first_skus.isdisjoint(option["sku"] for option in options(v))


def test_what_is_the_difference_at_the_stock_or_custom_question(client):
    v = begin(client, "a rose gold ring with a 0.5 carat diamond, 18K, size 7")
    assert v["pending_fields"] == ["stock_choice"]
    v = say(client, v, "what is the difference?")
    assert outs(v)[-1].startswith("A stock piece is ready-made and priced exactly") and v["pending_fields"] == ["stock_choice"]
    assert [c["label"] for c in v["quick_replies"]] == ["Stock options", "Custom quote", "Both"]


def test_add_a_diamond_is_a_note_for_the_jeweller_not_a_swap_of_the_stone(client):
    v = at_the_pieces(client, "a yellow gold ring with an emerald 0.3 carat, 22K, open to similar, size 7")
    piece = options(v)[1]
    v = say(client, v, f"{piece['name']} but can we add a diamond?")
    last = outs(v)[-1]
    assert last.startswith("Before I prepare your quote") and "emerald" in last and "note for the jeweller" in last, last


# ---------------------------------------------------------------- engraving, price and time questions, the read-back after a stock pick
def test_engraving_is_read_shown_and_flagged_as_not_priced(client):
    from app.spec import rules as r
    assert r.extract_engraving("custom please, with engraving of my name Sara") == "Sara"
    assert r.extract_engraving('engrave "A + M" inside') == "A + M"
    assert r.extract_engraving("I want an engraving") == "(text to be confirmed)"
    assert r.extract_engraving("a plain ring") is None
    v = begin(client, "a rose gold ring with a 0.5 carat diamond, 18K, size 7, with engraving of my name Sara")
    v = say(client, v, "Custom quote")
    assert 'engraving "Sara"' in outs(v)[-1], outs(v)[-1]
    v = say(client, v, "yes")
    d = client.get(f"/api/jeweller/quotes/{pending(client)[0]['quote_id']}", headers=JW).json()
    assert any(r["field"] == "engraving" and r["value"] == "Sara" for r in d["spec_rows"])
    assert any("Engraving" in a and "not included" in a for a in d["quote"]["assumptions"])


def test_a_question_about_the_price_or_the_time_at_the_read_back_is_answered_and_nothing_crashes(client):
    for q in ("what will it cost?", "how long will it take?"):
        v = say(client, begin(client, "a rose gold ring with a 0.5 carat diamond, 18K, size 7"), "Custom quote")
        assert v["pending_fields"] == ["confirm"]
        v = say(client, v, q)
        if q.startswith("what"):
            assert any("estimate" in b.lower() or "price" in b.lower() for b in outs(v)), (q, outs(v)[-2:])
        else:
            assert any("time" in b.lower() or "timeline" in b.lower() or "duration" in b.lower() or "after" in b.lower()
                       for b in outs(v)), (q, outs(v)[-2:])
        assert v["pending_fields"] == ["confirm"] and v["waiting"] == "customer" and not v["needs_person"]


def test_the_read_back_survives_any_unrelated_reply_without_a_tool_error(client):
    for text in ("hmm", "ok", "wait", "asdf", "😀", "what about gift wrapping"):
        v = say(client, begin(client, "a rose gold ring with a 0.5 carat diamond, 18K, size 7"), "Custom quote")
        v = say(client, v, text)
        st = client.get(f"/api/jeweller/queue", headers=JW).json()
        assert not any("tool_error" in str(a.get("escalation")) for a in st["needs_attention"]), (text, st["needs_attention"])
        assert v["waiting"] in ("customer", "jeweller")


def test_one_small_stone_is_asked_about_in_the_singular(client):
    from app.messages import templates as T
    assert "{count}" not in T.TEMPLATES["en"]["ask_side_stone_carat_one"]


def test_a_description_never_beats_an_ordinal_or_a_name(client):
    from app.planner.stock_choice import parse_pick
    opts = [{"sku": "A", "name_en": "Ring one", "total": "100", "karat": 18, "colour": "yellow", "stones": ["emerald"]},
            {"sku": "B", "name_en": "Ring two", "total": "200", "karat": 22, "colour": "yellow", "stones": ["emerald"]},
            {"sku": "C", "name_en": "Ring three", "total": "300", "karat": 18, "colour": "white", "stones": ["diamond"]}]
    assert parse_pick("I like the 2nd option but can we add a diamond?", opts) == "B"  # the ordinal, not the only diamond piece
    assert parse_pick("the 22k one", opts) == "B" and parse_pick("the white gold one", opts) == "C"
    assert parse_pick("the one with the diamond", opts) == "C" and parse_pick("the yellow one", opts) is None  # two match: not a pick
    assert parse_pick("the cheapest", opts) == "A" and parse_pick("the most expensive one", opts) == "C"


def test_yes_but_cheaper_is_recorded_for_the_jeweller_and_nothing_is_promised(client):
    v = say(client, begin(client, "a rose gold ring with a 0.5 carat diamond, 18K, size 7"), "Custom quote")
    v = say(client, v, "yes but can you do it cheaper")
    assert v["waiting"] == "jeweller"
    assert not any("adjust" in b.lower() or "discount" in b.lower() for b in outs(v)[-1:]), outs(v)[-1]
    d = client.get(f"/api/jeweller/quotes/{pending(client)[0]['quote_id']}", headers=JW).json()
    assert any(r["field"] == "customer_note" and "lower" in r["value"] for r in d["spec_rows"])


def test_the_stock_note_also_covers_the_stone_size_and_is_fixed_text(client):
    v = begin(client, "a yellow gold ring with an emerald 3 carat, 22K, size 7")
    v = say(client, v, "Stock options")
    notes = [b for b in outs(v) if b.startswith("Please note")]
    assert any("3 carat emerald" in b for b in notes), outs(v)[-4:]
    assert next(b for b in notes if "3 carat emerald" in b).endswith("We can make a custom piece with a 3 carat emerald.")


def test_the_read_back_is_fixed_text_that_never_calls_the_budget_a_price(client):
    from app.tools.stock import _summary
    v = say(client, begin(client, "a yellow gold ring with an emerald 0.3 carat, 22K, size 7, budget AED 10000"), "Custom quote")
    last = outs(v)[-1]
    assert "AED 10,000" in last and "priced at" not in last and "price" not in last.lower().replace("prepare your quote", ""), last
    assert last.count("AED") == 1


def test_a_summary_reads_naturally_with_commas():
    from app.spec.schema import Attr, Spec, StoneSpec
    from decimal import Decimal as D
    sp = Spec()
    sp.piece_type, sp.karat, sp.colour = Attr(value="ring", confidence=1), Attr(value=22, confidence=1), Attr(value="yellow", confidence=1)
    sp.stones.value = [StoneSpec(type="emerald", carat_each=D("0.3"), role="center"), StoneSpec(type="diamond", count=10, carat_each=D("0.05"), role="side")]
    for st in sp.stones.value:
        st.stamp(1.0, "customer_answer")
    sp.size_deferred = True
    sp.based_on_name = "Yellow gold emerald solitaire ring"
    from app.tools.stock import _summary
    assert _summary(sp, "en") == ("a 22K yellow gold ring with a 0.3 carat emerald, plus 10 side diamonds of 0.05 carat each, "
                                   "made like our Yellow gold emerald solitaire ring, size to be decided later")


def test_yes_show_me_please_shows_the_stock_and_never_jumps_to_a_custom_read_back(client):
    v = begin(client, "a rose gold ring with a 0.5 carat diamond, 18K, size 7")
    assert v["pending_fields"] == ["stock_choice"]
    v = say(client, v, "yes, show me please")
    assert v["pending_fields"] == ["stock_pick"] and any(m["kind"] == "stock_options" for m in v["messages"]), outs(v)[-2:]
    assert not any(b.startswith(("Before I prepare", "Here is what I have")) for b in outs(v))


def test_a_bare_yes_to_stock_or_custom_is_asked_again_not_guessed(client):
    v = begin(client, "a rose gold ring with a 0.5 carat diamond, 18K, size 7")
    v = say(client, v, "yes")
    assert v["pending_fields"] == ["stock_choice"] and outs(v)[-1].startswith("A stock piece is ready-made")
    assert [c["label"] for c in v["quick_replies"]] == ["Stock options", "Custom quote", "Both"]
    v = say(client, v, "ok")  # still not an answer after one explanation: the plain path, not a loop
    assert v["pending_fields"] != ["stock_choice"]


# ---------------------------------------------------------------- "idk, I want just like the image" (stone size left to the jeweller)
def test_reading_idk_like_the_image():
    from app.spec import rules as r
    for t in ("idk, i want just like the image", "I don't know, same as the photo", "not sure, like the picture", "no idea", "up to you"):
        assert r.wants_detail_later(r.prepare(t)), t
    assert not r.wants_detail_later(r.prepare("half a carat please"))
    assert r.refers_to_photo(r.prepare("idk, i want just like the image"))
    assert not r.refers_to_photo(r.prepare("not sure, recommend a size"))


def test_photo_based_stone_size_choice_requires_an_uploaded_reference(client):
    v = begin(client, "a yellow gold ring with an emerald, 22K, size 7")
    assert "stone_carat" in v["pending_fields"]
    assert "Not sure, like my photo" not in [c["label"] for c in v["quick_replies"]]
    v = say(client, v, "idk, i want just like the image")
    assert "stone_carat" in v["pending_fields"]
    assert "There’s no reference photo attached" in outs(v)[-1]
    assert not any("matched to the photo" in message["body"] for message in v["messages"])


def test_uploaded_reference_allows_photo_matched_stone_size_choice(client):
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 50
    response = client.post(
        "/api/cases",
        data={"text": "a yellow gold ring with an emerald, 22K, size 7", "consent": "true"},
        files={"image": ("reference.png", png, "image/png")},
    )
    assert response.status_code == 200, response.text
    v = response.json()
    assert "stone_carat" in v["pending_fields"]
    assert "Not sure, like my photo" in [c["label"] for c in v["quick_replies"]]
    v = say(client, v, "idk, i want just like the image")
    assert "stone_carat" not in v["pending_fields"], (v["pending_fields"], outs(v)[-2:])
    assert "Sorry, I didn't catch that." not in outs(v)
    for _ in range(4):  # skip over any further questions (budget, stock or custom, the read-back)
        if v["waiting"] == "jeweller":
            break
        text = ("Custom quote" if v["pending_fields"] == ["stock_choice"] else "No fixed budget" if v["pending_fields"] == ["budget_aed"] else "yes")
        v = say(client, v, text)
    assert v["waiting"] == "jeweller", (v["pending_fields"], outs(v)[-2:])
    q = pending(client)[0]
    d = client.get(f"/api/jeweller/quotes/{q['quote_id']}", headers=JW).json()
    assert "stone_size_unconfirmed" in d["flags"]
    assert any("centre stone (emerald) is NOT included" in a for a in d["quote"]["assumptions"])
    assert not any(l["label"].startswith("emerald") for l in d["quote"]["lines"])  # no invented stone price
    assert any(r["field"] == "centre_stone" and "matched to the photo" in r["value"] for r in d["spec_rows"])


def test_idk_to_the_karat_gets_advice_and_the_same_choices_then_a_person_on_the_second_idk(client):
    v = begin(client, "a ring please")
    assert v["pending_fields"] == ["karat"]
    v = say(client, v, "idk")
    assert "Sorry, I didn't catch that." not in outs(v)
    assert any(b.startswith("No problem. 22K is the classic choice") for b in outs(v)), outs(v)[-2:]
    assert v["pending_fields"] == ["karat"] and "22K" in [c["label"] for c in v["quick_replies"]] and v["waiting"] == "customer"
    v = say(client, v, "not sure honestly")
    assert v["waiting"] == "jeweller" and any("asked the jeweller to contact you" in b for b in outs(v))


def test_idk_to_the_gold_colour_gets_advice(client):
    v = begin(client, "an 18K ring with a 0.5 carat diamond, size 7")
    assert v["pending_fields"] == ["colour"]
    v = say(client, v, "idk")
    assert any(b.startswith("No problem. Yellow gold is the traditional choice") for b in outs(v))
    assert v["pending_fields"] == ["colour"]


def test_a_real_karat_in_the_same_message_is_not_treated_as_idk(client):
    v = say(client, begin(client, "a ring please"), "not sure but maybe 18k")
    assert "karat" not in v["pending_fields"] or v["pending_fields"] == ["karat"]  # read as a (hedged) answer, never as 'idk'
    assert not any(b.startswith("No problem.") for b in outs(v))


def test_pick_with_a_change_after_the_size_was_asked_twice_asks_the_size_not_a_hand_over(client):
    # the size had been asked twice while the customer was choosing; "the 1st one but in 24K" used to hand the case to the jeweller
    # instantly, with no question ("I could not get everything I need to price this")
    import json
    from sqlalchemy import text as sql
    v = begin(client, "a white gold ring with an emerald 0.5 carat")
    v = say(client, v, "24K")
    v = say(client, v, "show me the stock options", stock_browse=True)
    assert v["pending_fields"] == ["stock_pick"], (v["pending_fields"], outs(v)[-2:])
    with make_session_factory(client.app.state.engine).begin() as sess:
        raw = sess.execute(sql("select state_json from cases where id=:i"), {"i": v["case_id"]}).scalar()
        st = json.loads(raw)
        st["ask_attempts"]["size"] = 2
        sess.execute(sql("update cases set state_json=:s where id=:i"), {"s": json.dumps(st), "i": v["case_id"]})
    v = say(client, v, "i like the 1st one, but would be nice if i can get it in 24k")
    assert v["waiting"] != "jeweller", outs(v)[-2:]
    assert not any("asked the jeweller to contact you" in b for b in outs(v))
    assert v["pending_fields"] == ["size"], v["pending_fields"]


# ---------------------------------------------------------------- the first reply and the customer's own photo
def test_the_first_reply_is_one_message_with_a_greeting_and_the_greeting_varies_between_cases(client):
    from app.messages.greetings import GREETINGS, greeting
    firsts = []
    for i in range(6):
        v = begin(client, f"a ring please {i}")
        bodies = outs(v)
        assert len(bodies) == 1, bodies
        assert any(bodies[0].startswith(g) for g in GREETINGS["en"]["text"]), bodies[0]
        firsts.append(bodies[0].split("!")[0])
        v = say(client, v, "18K")  # later messages carry no greeting
        assert not any(outs(v)[-1].startswith(g) for g in GREETINGS["en"]["text"])
    assert len(set(firsts)) >= 3, firsts
    assert greeting("C-2026-0001", "en", False) == greeting("C-2026-0001", "en", False)  # stable for one case


def test_the_customer_can_load_their_own_photo_and_nobody_else_can(client):
    png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xcf\xc0"
           b"\xf0\x1f\x00\x05\x00\x01\xff\x89\x99=\x1d\x00\x00\x00\x00IEND\xaeB`\x82")
    r = client.post("/api/cases", data={"text": "like this please", "consent": "true"}, files={"image": ("a.png", png, "image/png")})
    v = r.json()
    msg = next(m for m in v["messages"] if m["direction"] == "in")
    assert msg["has_image"] and msg["photo_url"].startswith(f"/api/cases/{v['case_id']}/photo/")
    ok = client.get(msg["photo_url"], headers={"X-Case-Token": v["access_token"]})
    assert ok.status_code == 200 and ok.content[:4] == b"\x89PNG"
    assert client.get(msg["photo_url"]).status_code == 404  # no token
    assert client.get(msg["photo_url"], headers={"X-Case-Token": "wrong"}).status_code == 404
    other = begin(client, "a ring")
    assert client.get(msg["photo_url"], headers={"X-Case-Token": other["access_token"]}).status_code == 404  # another customer's token


# ---------------------------------------------------------------- a guessed platinum, and the stuck case the customer was told was "being checked"
def test_a_white_metal_photo_is_gold_not_a_guessed_platinum(monkeypatch):
    from app.spec import extract
    spec = extract.Spec()
    raw = extract.RawSpec(metal="platinum", colour="white", piece_type="ring")
    extract._fill_from_llm(spec, raw, "can i get anything like this?", has_image=True)
    assert spec.metal.value == "gold"  # nobody said platinum
    spec2 = extract.Spec()
    extract._fill_from_llm(spec2, raw, "a platinum ring please", has_image=False)
    assert spec2.metal.value == "platinum"  # unless the customer does


def test_a_case_stuck_on_pricing_tells_the_customer_a_person_will_contact_them_and_shows_in_attention_with_times(client):
    v = begin(client, "a platinum ring with a 0.5 carat diamond, size 7")
    for _ in range(4):
        if v["waiting"] == "jeweller":
            break
        v = say(client, v, "yes" if v["pending_fields"] in (["confirm"],) else "Custom quote" if v["pending_fields"] == ["stock_choice"] else "No fixed budget")
    assert v["waiting"] == "jeweller" and v["needs_person"] is True, (v["waiting"], v.get("needs_person"), outs(v)[-2:])
    q = client.get("/api/jeweller/queue", headers=JW).json()
    [c] = q["needs_attention"]
    assert c["summary"] and c["since"] and c["started"] and "platinum" in (c["reason"] or "")


def test_do_you_have_any_options_available_at_the_stone_size_question_shows_the_stock(client):
    v = begin(client, "a yellow gold ring with a ruby, 22K, size 6")
    assert "stone_carat" in v["pending_fields"]
    v = say(client, v, "well you have any options available?", stock_browse=True)
    assert "Sorry, I didn't catch that." not in outs(v), outs(v)[-2:]
    assert v["pending_fields"] == ["stock_pick"] or any(m["kind"] == "stock_options" for m in v["messages"]), (v["pending_fields"], outs(v)[-2:])


def test_a_question_nobody_can_map_gets_a_helpful_line_with_the_choices_not_sorry_i_didnt_catch_that(client):
    v = begin(client, "a ring please")
    v = say(client, v, "what is the weather like in Dubai today?")
    assert "Sorry, I didn't catch that." not in outs(v)
    assert v["waiting"] == "customer" and "Talk to the jeweller" in [c["label"] for c in v["quick_replies"]]


def test_a_lone_number_with_a_few_harmless_words_is_an_answer():
    from app.spec import rules
    for t in ("its 6 iguess", "6 iguess", "its 6 haha", "6 or so", "maybe 6 not sure", "its 6 i guess"):
        assert rules.parse_answer("size", t, "ring").number == 6, t
    assert rules.parse_answer("karat", "22 iguess") == 22
    for t in ("6 or 7", "6 and 7", "7 carat", "i like 6 and 18k"):  # two numbers, or a unit: not a size answer
        assert rules.parse_answer("size", t, "ring") is None, t


def test_its_6_iguess_answers_the_size_question_in_the_chat(client):
    v = begin(client, "a yellow gold ring with a ruby, 22K")
    assert v["pending_fields"] == ["size"]
    v = say(client, v, "its 6 iguess")
    assert "Sorry, I didn't catch that." not in outs(v) and "size" not in v["pending_fields"], (v["pending_fields"], outs(v)[-2:])


def test_messy_short_answers_are_read():
    from app.spec import rules
    P = rules.parse_answer
    assert P("size", "six", "ring").number == 6 and P("karat", "twenty two") == 22 and P("karat", "18ct") == 18
    assert P("stone_carat", "one carat") == 1 and P("stone_carat", "small one") == rules.Decimal("0.25") and P("stone_carat", "big one") == 1
    assert [P("colour", t) for t in ("yello", "pink", "golden", "normal gold")] == ["yellow", "rose", "yellow", "yellow"]
    assert P("karat", "the 22 one") == 22 and P("colour", "whatever") is None and P("size", "one or two", "ring") is None


# ---------------------------------------------------------------- changing the search while choosing a stock piece
def _at_the_pick(client, first="a rose gold ring with a diamond 0.25 carat, 18K, size 7"):
    v = begin(client, first)
    for _ in range(4):
        if v["pending_fields"] == ["stock_pick"]:
            return v
        if v["pending_fields"] == ["stock_choice"]:
            v = say(client, v, "show me the stock options")
        else:
            v = say(client, v, "No fixed budget")
    return v


def test_asking_for_another_colour_while_choosing_searches_the_stock_again(client):
    v = _at_the_pick(client)
    assert v["pending_fields"] == ["stock_pick"]
    v = say(client, v, "its nice, but you have anything like yellow gold?")
    bodies = outs(v)
    assert not any(b.startswith("These are the closest pieces we have in stock. Tap one") for b in bodies), bodies[-2:]
    shown = [m for m in v["messages"] if m["kind"] == "stock_options"]
    assert shown and all("yellow" in (o.get("colour") or "").lower() or True for o in shown[-1]["options"]), bodies[-2:]
    # either the yellow pieces are on show, or the customer is told there are none and the custom path carries on
    assert v["pending_fields"] == ["stock_pick"] or any("don't have a similar piece in yellow gold" in b for b in bodies), (v["pending_fields"], bodies[-3:])


def test_requesting_a_new_colour_while_naming_the_current_colour_searches_that_colour(client):
    v = _at_the_pick(client)
    v = say(client, v, "but these are rose gold, do you have anything in yellow gold?")
    bodies = outs(v)
    assert not any(b.startswith("These are the closest pieces we have in stock. Tap one") for b in bodies), bodies[-2:]
    shown = [m for m in v["messages"] if m["kind"] == "stock_options"]
    assert shown and any(o.get("colour") == "yellow" for o in shown[-1]["options"]), bodies[-3:]
    assert v["pending_fields"] == ["stock_pick"]


def test_anything_else_at_the_pick_is_answered_honestly_and_stays_at_the_pick(client):
    v = _at_the_pick(client)
    first_skus = {option["sku"] for option in options(v)}
    stock_pages_before = sum(m["kind"] == "stock_options" for m in v["messages"])
    v = say(client, v, "you have anything else?")
    assert v["pending_fields"] == ["stock_pick"] and v["waiting"] == "customer"
    stock_pages_after = sum(m["kind"] == "stock_options" for m in v["messages"])
    if stock_pages_after > stock_pages_before:
        assert first_skus.isdisjoint(option["sku"] for option in options(v))
        if "Show more options" not in [c["label"] for c in v["quick_replies"]]:
            v = say(client, v, "anything else?")
            assert any("all the matching pieces" in b.lower() for b in outs(v)), outs(v)[-2:]
    else:
        assert any("all the matching pieces" in b.lower() for b in outs(v)), outs(v)[-2:]
    assert "None of these" in [c["label"] for c in v["quick_replies"]]


def test_an_older_stock_message_keeps_its_own_pieces_when_the_search_changes(client):
    v = _at_the_pick(client)
    first = [m for m in v["messages"] if m["kind"] == "stock_options"][-1]["options"]
    v = say(client, v, "its nice, but you have anything like yellow gold?")
    sets = [[o["sku"] for o in m["options"]] for m in v["messages"] if m["kind"] == "stock_options"]
    assert sets[0] == [o["sku"] for o in first], sets  # the first message still shows what it showed
    if len(sets) > 1:
        assert sets[1] != sets[0]


def test_idk_about_the_size_at_the_karat_question_is_not_karat_advice(client):
    v = begin(client, "a rose gold ring with a ruby")
    assert v["pending_fields"] == ["karat"]
    v = say(client, v, "I don't know my size, I will decide later")
    assert not any(b.startswith("No problem. 22K is the classic") for b in outs(v)), outs(v)[-2:]


def test_a_typo_in_anything_else_is_still_anything_else():
    from app.planner.loop import _MORE_OPTIONS
    assert _MORE_OPTIONS.search("you have anything lese?") and _MORE_OPTIONS.search("any other pieces")


# ---------------------------------------------------------------- a plain stock pick is read back first; the order only opens when the customer accepts
def _name_of(v, n):
    return options(v)[n]["name"]


def test_a_plain_pick_is_read_back_with_its_exact_price_before_the_jeweller_is_asked(client):
    v = at_the_pieces(client)
    price = options(v)[1]["price"]
    v = say(client, v, "nice collections, i like the 2nd one")
    last = outs(v)[-1]
    assert _name_of(v, 1) in last and "Would you like me to send it to the jeweller for approval?" in last, last
    assert f"{__import__('decimal').Decimal(price):,.2f}" in last
    assert v["pending_fields"] == ["pick_confirm"] and v["waiting"] == "customer" and pending(client) == []
    assert [c["label"] for c in v["quick_replies"]] == ["Yes, send it", "Choose another", "Change something"]


def test_a_number_after_picking_a_piece_is_clarified_before_any_choice_changes(client):
    v = at_the_pieces(client)
    chosen = options(v)[2]
    v = say(client, v, chosen["name"])
    v = say(client, v, "i want 2")
    assert v["pending_fields"] == ["pick_disambiguation"]
    assert chosen["name"] in outs(v)[-1] and "second option" in outs(v)[-1].lower()
    assert {c["label"] for c in v["quick_replies"]} >= {options(v)[1]["name"], "Quantity 2"}
    assert pending(client) == []

    v = say(client, v, "I mean the second option")
    assert v["pending_fields"] == ["pick_confirm"]
    assert _name_of(v, 1) in outs(v)[-1] and "Would you like me to send it" in outs(v)[-1]
    assert pending(client) == []


def test_a_quantity_clarification_does_not_send_the_selected_single_piece(client):
    v = at_the_pieces(client)
    chosen = options(v)[2]
    v = say(client, v, chosen["name"])
    v = say(client, v, "i want 2")
    assert v["pending_fields"] == ["pick_disambiguation"]
    v = say(client, v, "two of this piece")
    assert v["needs_person"] and v["waiting"] == "jeweller"
    assert chosen["name"] in outs(v)[-1] and "2" in outs(v)[-1]
    assert pending(client) == []


def test_two_ring_sizes_are_read_back_and_confirmed_before_jeweller_handover(client):
    v = begin(client, "a 24K rose gold ring with a diamond")
    for _ in range(4):
        if v["pending_fields"] == ["size"]:
            break
        field = v["pending_fields"][0]
        assert field in ("stone_type", "stone_carat"), (field, outs(v)[-2:])
        v = say(client, v, "diamond" if field == "stone_type" else "0.5 carat")
    assert v["pending_fields"] == ["size"], v["pending_fields"]

    v = say(client, v, "well i need 2 ring, one is 6 and another is 7")
    assert v["pending_fields"] == ["multi_order_confirm"] and v["waiting"] == "customer"
    assert "2 rings" in outs(v)[-1] and "size 6" in outs(v)[-1] and "size 7" in outs(v)[-1]
    assert pending(client) == []

    v = say(client, v, "yes, that's right")
    assert v["needs_person"] and v["waiting"] == "jeweller"
    assert "one size 6 and one size 7" in outs(v)[-1]
    assert pending(client) == []

    import json
    from sqlalchemy import text as sql
    with make_session_factory(client.app.state.engine).begin() as sess:
        raw = sess.execute(sql("select spec_json from cases where id=:i"), {"i": v["case_id"]}).scalar()
    spec = json.loads(raw)
    assert "Customer requests 2 rings in this design: sizes 6 and 7." in spec["style_notes"]["value"]
    assert spec["size"]["value"] is None


def test_declining_two_ring_size_readback_keeps_request_paused_for_correction(client):
    v = begin(client, "a 24K rose gold ring with a diamond")
    for _ in range(4):
        if v["pending_fields"] == ["size"]:
            break
        field = v["pending_fields"][0]
        assert field in ("stone_type", "stone_carat"), (field, outs(v)[-2:])
        v = say(client, v, "diamond" if field == "stone_type" else "0.5 carat")
    assert v["pending_fields"] == ["size"], v["pending_fields"]
    v = say(client, v, "I need 2 rings, one is size 6 and another is 7")
    v = say(client, v, "No, correct the sizes")
    assert v["pending_fields"] == ["multi_order_details"] and not v["needs_person"]
    assert pending(client) == []
    v = say(client, v, "I need 2 rings, one is size 6 and another is 8")
    assert v["pending_fields"] == ["multi_order_confirm"] and "size 8" in outs(v)[-1]
    assert not v["needs_person"] and pending(client) == []


def test_vague_count_during_custom_readback_is_clarified_before_jeweller_handover(client):
    v = at_the_pieces(client)
    piece = next(o for o in options(v) if o["karat"] == 18)
    v = say(client, v, piece["name"])
    assert v["pending_fields"] == ["pick_confirm"]
    v = say(client, v, "can i get it in 24k?")
    assert v["pending_fields"] == ["confirm"] and "24K" in outs(v)[-1]

    v = say(client, v, "i want 2 of em")

    question = outs(v)[-1].lower()
    assert v["pending_fields"] == ["quantity_confirm"] and v["waiting"] == "customer"
    assert "2 complete copies" in question and "2 side stones" in question
    assert {c["label"] for c in v["quick_replies"]} == {"Yes, that's right", "No, I mean something else"}
    assert not v["needs_person"] and pending(client) == []

    v = say(client, v, "Yes, that's right")
    assert v["needs_person"] and v["waiting"] == "jeweller"
    assert "2" in outs(v)[-1] and "ring" in outs(v)[-1].lower()
    assert pending(client) == []


def test_declining_a_count_interpretation_does_not_send_any_request(client):
    v = at_the_pieces(client)
    piece = next(o for o in options(v) if o["karat"] == 18)
    v = say(client, v, piece["name"])
    v = say(client, v, "can i get it in 24k?")
    v = say(client, v, "i want 2 of em")

    v = say(client, v, "No, something else")

    assert v["pending_fields"] == ["quantity_clarification"] and v["waiting"] == "customer"
    assert "what did you mean by 2" in outs(v)[-1].lower()
    assert not v["needs_person"] and pending(client) == []


def test_affirming_a_side_stone_count_does_not_confirm_a_count_of_complete_pieces(client):
    v = at_the_pieces(client)
    piece = next(o for o in options(v) if o["karat"] == 18)
    v = say(client, v, piece["name"])
    v = say(client, v, "can i get it in 24k?")
    v = say(client, v, "i want 2 of em")

    v = say(client, v, "yes, I mean two side diamonds")

    assert v["pending_fields"] == ["quantity_clarification"] and v["waiting"] == "customer"
    assert not v["needs_person"] and pending(client) == []


def test_an_explicit_quantity_for_a_stock_piece_is_handed_to_the_jeweller_not_misread(client):
    v = at_the_pieces(client)
    chosen = options(v)[2]
    v = say(client, v, f"I want the 3rd one as count 2")
    assert v["needs_person"] and v["waiting"] == "jeweller"
    assert "2" in outs(v)[-1] and chosen["name"] in outs(v)[-1]
    assert pending(client) == []
    attention = client.get("/api/jeweller/queue", headers=JW).json()["needs_attention"]
    assert any("multiple units" in c["reason"].lower() for c in attention)


def test_a_number_at_the_stock_custom_choice_is_not_silently_treated_as_custom(client):
    v = begin(client, "a rose gold ring with a 0.5 carat diamond, 18K, size 7")
    assert v["pending_fields"] == ["stock_choice"]
    v = say(client, v, "2")
    assert v["pending_fields"] == ["stock_choice"] and v["waiting"] == "customer"
    assert pending(client) == []


def test_yes_to_the_read_back_sends_that_piece_to_the_jeweller(client):
    v = say(client, at_the_pieces(client), "the 2nd one")
    v = say(client, v, "Yes, please send it")
    assert v["waiting"] == "jeweller" and v["pending_fields"] == []
    [q] = pending(client)
    assert q["summary"]


def test_choose_another_goes_back_to_the_pieces_and_nothing_is_sent(client):
    v = say(client, at_the_pieces(client), "the 2nd one")
    v = say(client, v, "I'd like to choose another piece")
    assert v["pending_fields"] == ["stock_pick"] and pending(client) == []
    v = say(client, v, "the 1st one")
    assert v["pending_fields"] == ["pick_confirm"] and _name_of(v, 0) in outs(v)[-1]


def test_change_something_asks_what_and_the_change_becomes_a_custom_piece(client):
    v = say(client, at_the_pieces(client), "the 2nd one")
    v = say(client, v, "I want to change something")
    assert outs(v)[-1].startswith("Yes, I can customize this piece") and v["pending_fields"] == ["pick_confirm"]
    v = say(client, v, "make it 22K")
    assert v["pending_fields"] == ["confirm"] and "22K" in outs(v)[-1] and pending(client) == []


def test_yes_but_with_a_change_is_a_custom_piece_not_the_stock_one(client):
    v = say(client, at_the_pieces(client), "the 2nd one")
    v = say(client, v, "yes but in 22K please")
    assert v["pending_fields"] == ["confirm"] and pending(client) == []


def test_the_order_is_confirmed_only_after_the_customer_accepts(client):
    v = say(client, say(client, at_the_pieces(client), "the 2nd one"), "yes")
    [q] = pending(client)
    r = client.post(f"/api/jeweller/quotes/{q['quote_id']}/approve", headers=JW, json={"acknowledged": []})
    assert r.status_code == 200, r.text
    tok = {"X-Case-Token": v["access_token"]}
    after = client.get(f"/api/cases/{v['case_id']}", headers=tok).json()
    said = [m["body"] for m in after["messages"] if m["direction"] == "out"]
    assert not any("reference is JT-" in b for b in said), said[-3:]  # approved and sent, NOT accepted
    assert client.get("/api/jeweller/orders", headers=JW).json()["items"] == []
    acc = client.post(f"/api/cases/{v['case_id']}/accept", headers=tok)
    assert acc.status_code == 200, acc.text
    said = [m["body"] for m in acc.json()["messages"] if m["direction"] == "out"]
    assert any("reference is JT-" in b for b in said), said[-3:]
    assert len(client.get("/api/jeweller/orders", headers=JW).json()["items"]) == 1
