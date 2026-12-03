"""One scenario per category of the conversation bible, with the model unreachable, judged turn by turn by its invariants
(tests/bible_runner.py). A change that brings back a class of failure the recordings showed fails here, not in front of a customer.
The whole bible (python tests/_replay_qirat_bible_once.py) is run against the live model before a release."""
import json
from pathlib import Path

import pytest

from app.config import Settings
from tests.bible_runner import run_conversation

BIBLE = Path(__file__).resolve().parents[2] / "test-conversations" / "qirat_conversation_bible.json"


def _slice():
    if not BIBLE.is_file():
        return []
    seen, picked = set(), []
    for scenario in json.loads(BIBLE.read_text(encoding="utf-8"))["scenarios"]:
        if "turns" in scenario and scenario["category"] not in seen:
            seen.add(scenario["category"])
            picked.append(scenario)
    return picked


@pytest.mark.parametrize("scenario", _slice(), ids=lambda s: f"{s['id']}-{s['category']}")
def test_bible_scenario(scenario, tmp_path):
    # the shop's real configuration (the other tests switch these features off)
    shop = Settings(stock_choice_enabled=True, confirm_before_quote_enabled=True, llm_talk=False, planner_use_llm=False)
    result = run_conversation(shop, scenario, tmp_path, offline=True)
    assert result["passed"], result["reason"]
