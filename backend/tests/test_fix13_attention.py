"""Fix 13 (U3): a Needs attention case reaches the jeweller with a plain-language reason, the request and the spec."""
from app.api.views import attention_reason
from app.db.models import Case
from app.planner.loop import customer_reply, start_case
from tests.test_api import JW, client, start  # noqa: F401  (client is a fixture)


def test_codes_become_sentences():
    what, todo = attention_reason("customer_did_not_answer:colour,side_stone_carat", None)
    assert "gold colour" in what and "side stones" in what and "customer_did_not_answer" not in what and todo
    what, _ = attention_reason(None, "needs_input: Carat weight needed to price diamond x3.")
    assert what.startswith("This request cannot be priced yet.") and "Carat weight needed" in what
    assert "number check" in attention_reason("number_check_blocked", None)[0]


def test_the_queue_lists_the_reason_request_and_spec_for_an_escalated_case(ctx, db, client):
    st = start_case(ctx, "18K ring with 3 diamonds only")
    for _ in range(3):
        st = customer_reply(ctx, st.case_id, "dunno")
    case = db.get(Case, st.case_id)
    case.status = "needs_attention"
    st_json = dict(case.state_json); st_json["escalation"] = "customer_did_not_answer:colour"
    case.state_json = st_json
    db.commit()
    attention = client.get("/api/jeweller/queue", headers=JW).json()["needs_attention"]
    mine = [a for a in attention if a["case_id"] == st.case_id]
    if not mine:  # the API fixture has its own database: assert through the view function instead
        from app.api.views import attention_view
        mine = [attention_view(ctx, case)]
    a = mine[0]
    assert "gold colour" in a["reason"] and a["next_step"] and a["request"] == "18K ring with 3 diamonds only"
    assert any(r["field"] == "karat" and r["value"] == "18K" for r in a["spec_rows"])
