"""The read-back before a custom quote.

Once everything needed is known (and before anything is priced), the assistant says what it understood in one message and asks if
it is right, and whether the budget is fixed or has some room. The answer is read here:

    yes       "yes", "correct", "that's right", "go ahead"           -> prepare the quote
    flexible  "yes, the budget is flexible", "some room"             -> prepare the quote; the jeweller is told the budget can flex
    fixed     "yes but the budget is fixed", "not more than that"    -> prepare the quote; the jeweller is told the budget is firm
    change    "no", "change something", "wrong"  (a short reply)     -> ask what to change, then read it back again
    None      anything longer or newer ("no, make it 22K")           -> read as the corrections it is, then read back again

Pure rules (no LLM); at most MAX_READBACKS read-backs per case, so a customer who keeps changing things is never blocked.
"""
from __future__ import annotations

import re

from app.spec import rules

MAX_READBACKS = 3

_FLEX = re.compile(r"flexible|flex\b|some room|a bit of room|room to|negotiable|can stretch|stretch|a little more|bit more|can go (?:a bit |a little )?"
                   r"(?:higher|over|up)|مرن|مرونة|يمكن (?:أن )?أزيد|فيه مجال")
_FIXED = re.compile(r"\bfixed\b|\bfirm\b|\bstrict\b|not more than|no more than|can'?t go|cannot go|\bmaximum\b|\bmax\b|\bfinal\b|ثابتة|لا تزيد|حد أقصى")
_CHANGE = re.compile(r"\bchange\b|\bwrong\b|\bincorrect\b|not (?:quite |really )?(?:right|correct)|\bno\b|\bnope\b|تغيير|أغير|خطأ|غير صحيح|^لا\b")
_CHANGE_ONLY = re.compile(r"^(?:i (?:want|would like|need) to |let me |can i |i'd like to )?change (?:something|anything|some things|a (?:thing|detail)|it)\b|^أريد تغيير شيء|^تغيير شيء")
_IMPLICIT_YES = re.compile(r"\b(?:let'?s do that|do that|that works for me|always been my favorite)\b")


_NO_BUDGET = re.compile(r"\bno (?:fixed |set |specific |particular )?budget\b|\b(?:don'?t|do not) (?:have|need) a (?:fixed |set |specific )?budget\b|\bwithout a budget\b|"
                        r"لا توجد ميزانية|ليس لدي ميزانية|بدون ميزانية")


def read_reply(text: str) -> str | None:
    t = rules.prepare(text or "").strip(" .!,؟?،")
    if not t:
        return None
    if _NO_BUDGET.search(t) and not _CHANGE_ONLY.search(t):
        return "yes"  # "no budget" is about the budget, not a "no" to the details
    if _FLEX.search(t) and not _FIXED.search(t):
        return "flexible"
    if _FIXED.search(t) and not _FLEX.search(t):
        return "fixed"
    if _IMPLICIT_YES.search(t):
        return "yes"
    if rules.is_affirmative(text):
        return "yes"
    if _CHANGE_ONLY.search(t) or (_CHANGE.search(t) and len(t.split()) <= 4):
        return "change"
    return None
