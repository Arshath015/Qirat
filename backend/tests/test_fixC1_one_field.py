"""Only one spec field is ever asked per message, in English and Arabic (root cause: ask_customer merged up to two due fields
into one template call, and read-backs were grouped rather than split)."""
import re

import pytest

from app.messages.templates import TEMPLATES
from app.planner.loop import customer_reply, start_case
from app.spec.extract import extract
from app.config import Settings
from app.tools import call_tool
from app.db.models import Outbox

S = Settings()
# which spec field each placeholder speaks about
FIELD_OF = {
    "karat_options": "karat", "karat_value": "karat", "size_value": "size", "size_options": "size", "colour": "colour", "piece": "piece_type",
    "stone": "stone", "stone_name": "stone", "count": "stone", "carat_options": "stone", "carat_value": "stone",
    "stone_a": "stone", "stone_b": "stone",
    "suggested_carat": "stone", "suggested_low": "stone", "suggested_high": "stone", "budget": "budget_aed", "budget_text": "budget_aed",
}
# The customer's OWN budget echoed back as context in the fitted-size suggestion: the question is still only about the size.
ECHOED_CONTEXT = {("ask_stone_carat_fit", "budget"), ("ask_stone_carat_fit_unsure", "budget")}
QUESTION_PREFIXES = ("ask_", "confirm_")


def question_templates():
    for lang, table in TEMPLATES.items():
        for name, text in table.items():
            if name.startswith(QUESTION_PREFIXES):
                yield lang, name, text


@pytest.mark.parametrize("lang,name,text", list(question_templates()), ids=lambda v: str(v)[:40])
def test_no_question_template_speaks_about_more_than_one_field(lang, name, text):
    fields = {FIELD_OF[p] for p in re.findall(r"\{(\w+)\}", text) if (name, p) not in ECHOED_CONTEXT}
    unknown = [p for p in re.findall(r"\{(\w+)\}", text) if p not in FIELD_OF]
    assert not unknown, f"{lang}/{name}: placeholder(s) {unknown} are not mapped to a field: add them to FIELD_OF"
    assert len(fields) <= 1, f"{lang}/{name} references several fields: {sorted(fields)}"
    assert len(re.findall(r"[?؟]", text)) <= 1, f"{lang}/{name} asks more than one question"


def one_question(out):
    assert len(out.questions) == 1, [q.field for q in out.questions]
    assert len(re.findall(r"[?؟]", out.message)) <= 1, out.message


def test_ask_customer_asks_one_field_whatever_is_due(ctx):
    specs = [
        extract("hello", llm=None, settings=S).spec,                                   # everything missing
        extract("gold ring", llm=None, settings=S).spec,                               # karat, size, colour all due
        extract("a ring, 18k probably? and my size is maybe 7", llm=None, settings=S).spec,      # two hedged read-backs due at once
        extract("a ring with 3 diamonds only", llm=None, settings=S).spec,            # side stone type + carat + karat...
    ]
    for lang in ("en", "ar"):
        for spec in specs:
            out = call_tool("ask_customer", ctx, {"spec": spec, "language": lang})
            one_question(out)


def test_two_hedged_values_are_read_back_in_two_messages(ctx):
    spec = extract("a ring, 18k probably? and my size is maybe 7", llm=None, settings=S).spec
    assert {"karat", "size"} <= set(spec.needs_question(0.6))  # both are due...
    out = call_tool("ask_customer", ctx, {"spec": spec})
    assert [q.field for q in out.questions] == ["karat"] and out.confirming == ["karat"]  # ...but karat is asked first, alone
    out = call_tool("ask_customer", ctx, {"spec": spec, "already_asked": ["karat"]})
    assert [q.field for q in out.questions] == ["size"]


@pytest.mark.parametrize("first,replies", [
    ("Like this ring but I'd like it smaller", ["hmm 18k probably?", "yes", "ok size 7 then", "0.5 carat", "diamond"]),
    ("مقاس 14، وش يصير لو حطينا 3 فصوص فقط بدل اللي بالصورة؟", ["خاتم", "ما أدري، يمكن 18؟", "نعم، ألماس", "ذهب وردي", "0.02 قيراط"]),
])
def test_a_whole_conversation_never_asks_two_fields_in_one_message(ctx, db, first, replies):
    st = start_case(ctx, first)
    for reply in [None, *replies]:
        if reply is not None:
            st = customer_reply(ctx, st.case_id, reply)
        assert len(st.pending_fields) <= 1, st.pending_fields
    for m in db.query(Outbox).filter_by(kind="question"):
        assert len(re.findall(r"[?؟]", m.body)) <= 1, m.body
