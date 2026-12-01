import json
from decimal import Decimal as D

import pytest

from app.config import Settings
from app.llm.base import LLMProviderError
from app.llm.fake import FakeLLM
from app.spec.extract import Method, extract
from app.spec.rules import extract_rules, parse_answer

S = Settings()


def test_rules_english_brief():
    r = extract_rules("Like this ring, in 18K rose gold, under AED 6,000. 0.5 carat diamond")
    assert (r["piece_type"], r["metal"], r["karat"], r["colour"]) == ("ring", "gold", 18, "rose")
    assert r["budget_aed"] == D("6000")
    assert r["stones"][0].type == "diamond" and r["stones"][0].carat_each == D("0.5")


def test_rules_arabic_brief():
    r = extract_rules("أريد خاتم ذهب عيار ١٨ لون وردي، ميزانيتي ٦٠٠٠ درهم، مقاس ١٤")
    assert (r["piece_type"], r["metal"], r["karat"], r["colour"]) == ("ring", "gold", 18, "rose")
    assert r["budget_aed"] == D("6000")
    assert r["size"].number == D("14")


def test_karat_is_not_mistaken_for_stone_carat():
    r = extract_rules("a diamond ring in 18 carat gold")
    assert r["karat"] == 18
    assert r["stones"][0].carat_each is None


def test_earrings_not_read_as_ring():
    assert extract_rules("gold earrings")["piece_type"] == "earrings"


def test_nothing_invented_from_empty_text():
    r = extract_rules("hello")
    assert r["piece_type"] is None and r["karat"] is None and r["stones"] == []


def test_confidence_stated_vs_missing():
    res = extract("18K rose gold ring", llm=None, settings=S)
    sp = res.spec
    assert sp.karat.confidence == 0.9 and sp.karat.source.value == "text"
    assert not sp.size.present and "missing:size" in sp.flags
    assert sp.needs_question() == ["size"]
    assert res.method is Method.RULES_ONLY


def test_llm_fills_gaps_with_lower_confidence():
    llm = FakeLLM([json.dumps({"piece_type": "ring", "karat": 18, "colour": "rose", "metal": "gold",
                               "stones": [{"type": "diamond", "count": 1, "carat_each": 0.5}]})])
    res = extract("something elegant for my wife", llm=llm, settings=S)
    assert res.spec.piece_type.value == "ring" and res.spec.piece_type.confidence == 0.65
    assert res.method is Method.LLM


def test_photo_values_get_photo_source_and_confidence():
    llm = FakeLLM([json.dumps({"piece_type": "ring", "colour": "yellow", "stones": []})])
    res = extract("like this", llm=llm, settings=S, image=b"\xff\xd8fake")
    assert res.spec.colour.source.value == "photo" and res.spec.colour.confidence == 0.6
    assert llm.calls[0]["image"] is True
    assert res.spec.overall_confidence == 0.0  # karat unknown


def test_text_beats_llm_and_llm_never_overrides_rules():
    llm = FakeLLM([json.dumps({"karat": 22, "colour": "yellow", "piece_type": "ring"})])
    res = extract("ring in 18K", llm=llm, settings=S)
    assert res.spec.karat.value == 18 and res.spec.piece_type.value == "ring"
    assert not res.spec.colour.present  # no colour was named: the model's "yellow" is not recorded


def test_invalid_json_is_repaired_on_retry():
    llm = FakeLLM(["not json", json.dumps({"colour": "white"})])
    res = extract("a gold ring", llm=llm, settings=S)
    assert res.method is Method.LLM_REPAIRED and res.spec.colour.value == "white"


def test_invalid_enum_rejected_then_degrades_to_rules():
    llm = FakeLLM(["{\"karat\": 17}"] * 5)
    res = extract("a gold ring", llm=llm, settings=S)
    assert res.method is Method.DEGRADED_TO_RULES
    assert res.spec.piece_type.value == "ring" and not res.spec.karat.present


def test_llm_failure_degrades_without_crashing():
    class Boom(FakeLLM):
        def generate_json(self, *a, **k):
            raise LLMProviderError("down")
    res = extract("a gold ring", llm=Boom(), settings=S)
    assert res.method is Method.DEGRADED_TO_RULES


def test_answer_to_question_has_full_confidence_and_merges():
    first = extract("18K rose gold ring", llm=None, settings=S).spec
    second = extract("14", llm=None, settings=S, existing=first, answering_field="size").spec
    assert second.size.value.number == D("14") and second.size.confidence == 1.0
    assert second.size.source.value == "customer_answer"
    assert second.karat.value == 18 and second.version == first.version + 1
    assert second.needs_question() == []


def test_stone_without_carat_triggers_stone_carat_question():
    sp = extract("18K white gold ring with a diamond, size 12", llm=None, settings=S).spec
    assert sp.needs_question() == ["stone_carat"]
    sp2 = extract("0.4", llm=None, settings=S, existing=sp, answering_field="stone_carat").spec
    assert sp2.stones.value[0].carat_each == D("0.4") and sp2.needs_question() == []


def test_parse_answer_variants():
    assert parse_answer("karat", "18k") == 18 and parse_answer("karat", "22") == 22
    assert parse_answer("karat", "عيار ٢١") == 21
    assert parse_answer("budget_aed", "5000") == D("5000")
    assert parse_answer("colour", "white gold") == "white"
    assert parse_answer("size", "12", "ring").number == D("12")
    assert parse_answer("size", "18 cm", "bracelet").kind == "length_cm"


def test_implausible_values_are_flagged_not_silently_priced():
    sp = extract("18K gold ring with a 50 carat diamond size 12", llm=None, settings=S).spec
    assert "implausible:stone_carat" in sp.flags
    assert "implausible:size" in extract("18K gold ring size 400", llm=None, settings=S).spec.flags
    assert "implausible:size" not in extract("18K gold ring size 12", llm=None, settings=S).spec.flags


def test_platinum_does_not_need_a_karat_and_is_flagged_unsupported():
    sp = extract("platinum ring size 12", llm=None, settings=S).spec
    assert "unsupported_metal:platinum" in sp.flags and sp.needs_question() == []


def test_an_inferred_karat_is_confirmed_with_the_customer_not_accepted():
    llm = FakeLLM([json.dumps({"piece_type": "ring", "karat": 24, "colour": "yellow", "metal": "gold"})])
    sp = extract("something nice", llm=llm, settings=S).spec
    assert sp.karat.value == 24 and sp.karat.confidence == 0.65
    assert "karat" in sp.needs_question()  # price-driving: must be confirmed
    assert "colour" in sp.needs_question()  # a yellow nobody named is not kept: the colour is asked
    assert "piece_type" not in sp.needs_question()  # other inferred fields are only flagged
    confirmed = extract("22K", llm=None, settings=S, existing=sp, answering_field="karat").spec
    assert confirmed.karat.value == 22 and "karat" not in confirmed.needs_question()
