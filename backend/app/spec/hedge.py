"""Hedge detection: "18 I think?", "maybe 7, not totally sure", "ما أدري، يمكن 18؟" are NOT firm answers.

A value the customer stated in a hedged clause is capped below the ask threshold (HEDGE_CAP) whatever was parsed, so it is
confirmed with them rather than trusted. Works clause by clause so "18K, size maybe 7" hedges the size but not the karat.

Clause rules:
  * text is split at . ! ? , ; newline (and the Arabic ، ؟) and at the words "and" / "but";
  * a clause is hedged if it contains a hedge marker (maybe, probably, I think, not sure, no idea, roughly, ...),
    or it is a short clause ending in "?" (an answer phrased as a question: "18 I think?", "half a carat?");
  * a clause made only of hedge words ("not totally sure") hedges the clause before it.
"around" / "about" are soft markers: they hedge a size or a karat, but not a budget ("around AED 5,000" is how people
say a budget, and it is still the customer's own figure).
"""
from __future__ import annotations

import re

from .rules import prepare

# Arabic patterns are written in the folded form produced by rules.prepare (hamza/ta-marbuta/diacritics folded).
_EN = (
    r"maybe|perhaps|probably|possibly|i think|i guess|i believe|i suppose|not (?:totally |completely |entirely |100% |really |"
    r"very )?(?:sure|certain)|unsure|no idea|i don'?t know|dunno|hmm+|kind of|sort of|or so|roughly|approximately|somewhere|ish"
)
_AR = "يمكن|ممكن|احتمال|اظن|اعتقد|تقريبا|ما ادري|مدري|مو متاكد|مب متاكد|مش متاكد|مش عارف|مو عارف|ما اعرف|مادري"
_HARD_RE = re.compile(rf"\b(?:{_EN})\b|(?:{_AR})", re.I)
_SOFT_RE = re.compile(r"\b(?:around|about|small|tiny|little|big|large|huge)\b|(?:حوالي|حدود)", re.I)
_LEANING_RE = re.compile(r"\b(?:i(?:'m| am)\s+)?lean(?:ing)?\s+(?:towards?|to)\b|اميل\s+الي", re.I)
_SPLIT = re.compile(r"[^.!?؟,،;\n]+[.!?؟,،;\n]*")
_CONJ = re.compile(r"\s+(?:and|but)\s+", re.I)


def _clauses(text: str) -> list[str]:
    out: list[str] = []
    # a "." or "," between digits is part of a number ("0.5", "5,000"), not a clause break
    t = re.sub(r"(?<=\d)\.(?=\d)", "\x00", prepare(text))
    t = re.sub(r"(?<=\d),(?=\d)", "\x01", t)
    for seg in _SPLIT.findall(t):
        parts = _CONJ.split(seg)
        # keep the terminator (e.g. "?") on the last part of the segment
        out.extend(p.replace("\x00", ".").replace("\x01", ",") for p in parts if p.strip())
    return out


def _words(s: str) -> list[str]:
    return re.findall(r"[\w']+", s)


def _clause_hedged(clause: str, soft: bool) -> bool:
    if _HARD_RE.search(clause):
        return True
    if soft and _SOFT_RE.search(clause):
        return True
    return clause.rstrip().endswith(("?", "؟")) and len(_words(clause)) <= 6


def _hedge_only(clause: str) -> bool:
    """'not totally sure', 'i guess': nothing left once the hedge words are removed."""
    rest = _HARD_RE.sub(" ", clause)
    rest = _SOFT_RE.sub(" ", rest)
    return _HARD_RE.search(clause) is not None and not re.search(r"\d", rest) and len(_words(rest)) <= 1


def clause_flags(text: str, soft: bool = True) -> list[tuple[str, bool]]:
    """[(clause, hedged)] with hedge-only clauses attached to the clause before them."""
    cl = [[c, _clause_hedged(c, soft)] for c in _clauses(text)]
    for i, (c, h) in enumerate(cl):
        if h and i > 0 and _hedge_only(c):
            cl[i - 1][1] = True
    return [(c, h) for c, h in cl]


def message_hedged(text: str, soft: bool = True) -> bool:
    return any(h for _, h in clause_flags(text, soft))


def has_explicit_hedge_marker(text: str, soft: bool = True) -> bool:
    return any(_HARD_RE.search(clause) or (soft and _SOFT_RE.search(clause))
               for clause in _clauses(text))


def hedged_tokens(text: str, tokens: list[str], soft: bool = True) -> bool | None:
    """True if every clause that mentions one of ``tokens`` (regex fragments) is hedged; False if one is firm;
    None if none of the clauses mentions any of them."""
    pats = [re.compile(rf"(?<![\w.]){t}(?![\w]|\.\d)", re.I) for t in tokens if t]
    seen: list[bool] = []
    for clause, hedged in clause_flags(text, soft):
        if any(p.search(clause) for p in pats):
            seen.append(hedged)
    if not seen:
        return None
    return all(seen)


# ---------------------------------------------------------------------------- applying hedges to a spec
_CARAT_WORDS = {"0.5": [r"half", r"1/2", "نصف"], "0.25": [r"quarter", r"1/4", "ربع"], "0.75": [r"three quarters?", "ثلاثه ارباع"]}


def _num(d) -> str:
    return format(d.normalize(), "f")


def tokens_for(name: str, value) -> list[str]:
    """Regex fragments that would quote ``value`` in the customer's own words."""
    from . import rules
    if name == "karat":
        return [rf"{value}(?:\s*(?:k|kt|karat|carat))?"]
    if name == "size":
        return [re.escape(_num(value.number))]
    if name == "colour":
        return list(rules.COLOUR_KEYWORDS.get(value, []))
    if name == "piece_type":
        return list(rules.PIECE_KEYWORDS.get(value, []))
    if name == "budget_aed":
        out = [re.escape(_num(value))]
        if value == value.to_integral():
            out.append(re.escape(f"{int(value):,}"))
        return out
    if name == "stones":  # type words and the carat number/word are checked separately (see apply_hedges)
        toks: list[str] = []
        for s in value or []:
            if s.role == "center":
                toks += list(rules.STONE_KEYWORDS.get(s.type, []))
        return toks
    return []


def carat_tokens(value) -> list[str]:
    toks: list[str] = []
    for s in value or []:
        if s.role == "center" and s.carat_each is not None:
            c = _num(s.carat_each)
            toks += [re.escape(c), re.escape(c.lstrip("0"))] + _CARAT_WORDS.get(c, [])
    return toks


def apply_hedges(spec, text: str, asked: list[str] | None = None) -> None:
    """Cap (and mark) every field this message set from the customer's own words if they said it with a hedge.
    ``spec`` is the spec built from THIS message only, so earlier firm values are never touched."""
    from . import rules
    from .schema import HEDGE_CAP, Source
    if not message_hedged(text):
        return
    asked_fields = set(asked or [])
    for name in ("karat", "size", "colour", "piece_type", "budget_aed"):
        a = getattr(spec, name)
        if not a.present or a.source not in (Source.TEXT, Source.CUSTOMER_ANSWER):
            continue
        matching_clauses = [
            clause for clause, _ in clause_flags(text)
            if any(re.search(rf"(?<![\w.]){token}(?![\w]|\.\d)", clause, re.I)
                   for token in tokens_for(name, a.value))
        ]
        if (name == "karat" and any(_LEANING_RE.search(clause) for clause in matching_clauses)):
            a.confidence = min(a.confidence, 0.7)
            a.hedged = False
            continue
        if (name == "colour" and matching_clauses
                and rules.colour_mentions(text)[:1] == [a.value]
                and re.search(r"\b(?:better|prefer)\b.{0,80}\bthan\b", rules.prepare(text))):
            continue
        # "around", "small", "big" qualify a number; they say nothing about whether it is a ring, or gold, or white
        soft = name in ("karat", "size")
        h = hedged_tokens(text, tokens_for(name, a.value), soft=soft)
        if h is None and name in asked_fields:  # an answer to the question we just asked, worded without quoting the value
            h = message_hedged(text, soft=soft)
        if h:
            a.confidence = min(a.confidence, HEDGE_CAP)
            a.hedged = True
    # stones: the centre stone's TYPE and CARAT are hedged separately ("diamond, maybe 0.5 carat" hedges only the carat)
    centre = spec.centre_stone()
    if centre is not None:
        for field, toks, asked_name in (("type", tokens_for("stones", spec.stones.value), "stone_type"),
                                        ("carat", carat_tokens(spec.stones.value), "stone_carat")):
            p = centre.p(field)
            if p.source not in (Source.TEXT.value, Source.CUSTOMER_ANSWER.value):
                continue
            h = hedged_tokens(text, toks, soft=True)
            if h is None and asked_name in (asked or []):
                h = message_hedged(text)
            if h:
                centre.set_field(field, min(p.confidence, HEDGE_CAP), p.source, True)
