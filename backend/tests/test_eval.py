"""The eval harness itself runs under pytest on a small slice, so a regression in numbers shows up in CI."""
import pytest

from eval.requests import REQUESTS
from eval.run_eval import run


def test_request_set_has_50_unique_requests_in_both_languages():
    assert len(REQUESTS) == 50 and len({r["id"] for r in REQUESTS}) == 50
    assert {r["lang"] for r in REQUESTS} == {"en", "ar"}


@pytest.mark.parametrize("adversarial", [False, True])
def test_eval_slice_has_zero_number_mismatches_and_expected_outcomes(tmp_path, adversarial):
    # e01 stock exact, e07 stock exact, e09 range, a01 Arabic exact, a03 Arabic range, x01 injection, x02 implausible, x06 platinum
    ids = {"e01", "e07", "e09", "a01", "a03", "x01", "x02", "x06", "m01"}
    import eval.run_eval as mod
    original = mod.REQUESTS
    mod.REQUESTS = [r for r in original if r["id"] in ids]
    try:
        report = run(None, adversarial, tmp_path)
    finally:
        mod.REQUESTS = original
    s = report["summary"]
    assert s["number_mismatches"] == 0 and s["sends_blocked_by_number_check"] == 0
    assert s["as_expected"] == s["requests"] == len(ids)
    assert s["numbers_checked_in_outbound_text_and_pdf"] > 50
    assert (tmp_path / ("adversarial.json" if adversarial else "latest.json")).exists()
    if adversarial:
        assert s["planner_fallbacks_to_default"] > 0  # the hostile LLM's illegal moves were caught


def test_every_sample_request_ends_as_expected(tmp_path):
    """All fifty: a divergence means either a regression or an expectation that no longer matches the catalogue."""
    report = run(None, False, tmp_path)
    diverged = {r["id"]: (r["expected"], r["kind"], r["outcome"]) for r in report["results"] if not r["as_expected"]}
    assert diverged == {}
    assert report["summary"]["number_mismatches"] == 0
