"""Found on the hosted demo: while the stone size was the open question, "My budget is around AED 6000" was read as a
6000 carat diamond."""
from decimal import Decimal

import pytest

from app.spec import rules


@pytest.mark.parametrize("text", [
    "My budget is around AED 6000", "budget 6000", "I can spend up to 5,000 dirhams", "AED 4000 max",
    "ميزانيتي حوالي 6000 درهم",
])
@pytest.mark.parametrize("field", ["stone_carat", "side_stone_carat"])
def test_money_is_never_a_stone_size(field, text):
    assert rules.parse_answer(field, text) is None


@pytest.mark.parametrize("text, carat", [
    ("0.5", "0.5"), ("about 0.75", "0.75"), ("1 carat, my budget is AED 6000", "1"), ("half a carat", "0.5"),
])
def test_a_stone_size_is_still_read(text, carat):
    assert rules.parse_answer("stone_carat", text) == Decimal(carat)
