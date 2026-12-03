"""Data-driven conversation bible: scripted conversations through the real API, judged on every single turn.

A scenario is a list of turns plus the conditions it runs under (today's rate missing, the model unreachable, Arabic). Two kinds of
checks apply:

* what the scenario itself expects of a turn (cards shown, a value recorded, words present or absent);
* INVARIANTS, which hold for every customer turn of every scenario, whatever is typed. They are the classes of failure the recorded
  conversations showed, stated generally so that a new phrasing cannot slip past them:

    reply        the customer is never left without an answer
    browse       a request to see pieces ends in real cards or a specific reason; nothing claims to show what is not shown
    claims       nothing says the customer has, said or chose something that was never recorded
    repeat       the same question is not sent twice running, word for word
    known        a detail already settled is not asked again
    numbers      every figure comes from the rate log, the catalogue, the pricing engine or the customer
    language     an Arabic conversation is answered in Arabic
    ack          a detail the customer changes is acknowledged in that same reply
"""
from __future__ import annotations

import json
import re
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.db.base import make_session_factory
from app.db.models import AuditLog, Case, GoldRateLog, PriceBook, QuoteRow
from app.llm.base import LLMProvider, LLMProviderError
from app.messages.greetings import strip_greeting
from app.numcheck.check import extract_numbers
from app.planner.intent import wants_to_browse
from app.planner.reply import customer_facts
from app.planner.state import CaseState
from app.seed import seed
from app.spec.schema import KARATS
from app.tools.core import utcnow

JEWELLER = {"Authorization": "Bearer bible-replay", "X-Jeweller-Name": "Replay Jeweller"}
# the honest "nothing to show" messages, by their fixed words
NO_CARDS_REASON = re.compile(
    r"don't have (?:a|any) ready-made|couldn't find any priced|couldn't find a matching in-stock piece within your budget|"
    r"can't display stock cards|all the matching pieces|لا تتوفر لدينا|لا يتوفر لدينا|لم أجد|لا يمكنني عرض|هذه كل القطع", re.I)
CLAIMS_TO_SHOW = re.compile(
    r"i(?:'|’)?ll show|i will show|let me show|happy to show|can (?:certainly )?show you|here(?:'|’)?s our|here (?:are|is) "
    r"(?:our|some pieces|more pieces|the closest pieces|the pieces|pieces)|سأعرض|إليك (?:بعض |المزيد من )?(?:القطع|قطع)", re.I)
CLAIMS_BUDGET = re.compile(r"(?<!do )you have a budget|your budget|budget of AED|ميزانيتك", re.I)
QUESTION_FIELDS = ("piece_type", "karat", "colour", "size")


class DownLLM(LLMProvider):
    """The model is unreachable: every call fails, as when all keys are rate limited."""

    def generate_json(self, system, user, *, model=None, image=None, image_mime="image/jpeg", temperature=None):
        raise LLMProviderError("model unreachable (bible condition)")

    def generate_text(self, *args, **kwargs):
        raise LLMProviderError("model unreachable (bible condition)")


class Violation(Exception):
    pass


class ModelMeter:
    """Did the model really answer this customer turn? Reads the provider's own counters and the audit trail around it.

        degraded   a model request failed (after rotation, fallback model and waiting) or the reading fell back to the rules
        fallback   answered by the fallback language model
        model      at least one model request was answered
        none       the turn needed no model (a tapped choice, an Arabic yes handled by code, ...)
    """

    def __init__(self, app):
        self.app = app

    def _read(self, case_id: str | None) -> tuple[int, int, int, int]:
        stats = getattr(self.app.state.llm, "stats", {})
        served = sum(v for k, v in stats.items() if str(k).startswith("served:"))
        fallback = stats.get(f"served:{self.app.state.settings.llm_fallback_model}", 0) if stats else 0
        rules_only = 0
        if case_id:
            with self.app.state.sessions() as s:
                rules_only = sum(1 for row in s.query(AuditLog).filter_by(case_id=case_id, tool="extract_spec")
                                 if (row.output_json or {}).get("method") == "degraded_to_rules")
        return served, stats.get("failed", 0) if stats else 0, fallback, rules_only

    def start(self, case_id: str | None) -> None:
        self.before = self._read(case_id)

    def finish(self, case_id: str | None) -> dict:
        served, failed, fallback, rules_only = (b - a for a, b in zip(self.before, self._read(case_id)))
        turn = {"model_calls": served, "failed_calls": failed, "fallback_model_calls": fallback,
                "degraded": bool(failed or rules_only)}
        if turn["degraded"]:  # say why, so a degraded turn is never a mystery
            turn["why"] = {"provider_errors": list(getattr(self.app.state.llm, "errors", []))[-3:],
                           "reading_fell_back_to_rules": rules_only}
        return turn


def model_totals(turns: list[dict]) -> dict:
    return {"why_degraded": [t["why"] for t in turns if t.get("why")][:5],
            "turns": len(turns), "turns_answered_by_model": sum(t["model_calls"] > 0 for t in turns),
            "turns_needing_no_model": sum(t["model_calls"] == 0 and not t["degraded"] for t in turns),
            "degraded_turns": sum(t["degraded"] for t in turns),
            "turns_using_fallback_model": sum(t["fallback_model_calls"] > 0 for t in turns),
            "model_calls": sum(t["model_calls"] for t in turns), "failed_calls": sum(t["failed_calls"] for t in turns)}


def transcript_violations(transcript: list[dict]) -> list[str]:
    """The invariants that can be read off any recorded transcript (applied to the original S-scenarios as well)."""
    problems = []
    for number, row in enumerate(transcript, 1):
        if row.get("role") != "customer" or row.get("http_status") != 200:
            continue
        said, answered = row.get("text", ""), row.get("assistant", [])
        bodies = " ".join(m.get("body") or "" for m in answered)
        cards = [o for m in answered if m.get("kind") == "stock_options" for o in m.get("options") or []]
        if not answered:
            problems.append(f"turn {number} reply: no answer to {said[:60]!r}")
            continue
        if wants_to_browse(said) and not cards and not NO_CARDS_REASON.search(bodies):
            problems.append(f"turn {number} browse: neither cards nor a reason for {said[:60]!r}")
        if CLAIMS_TO_SHOW.search(bodies) and not cards:
            problems.append(f"turn {number} browse: claims to show but shows nothing")
    return problems


def _question_core(body: str) -> str:
    body = strip_greeting(body)
    if re.match(r"(?:Got it|Updated|تم تسجيل|تم التحديث):", body):
        parts = re.split(r"\.\s+", body, maxsplit=1)
        body = parts[1] if len(parts) > 1 else body
    return body.strip()


class Session:
    def __init__(self, settings, conditions: dict, root: Path):
        self.conditions = conditions
        root.mkdir(parents=True, exist_ok=True)
        settings = settings.model_copy(update={
            "database_url": f"sqlite:///{root / 'bible.db'}", "media_dir": str(root / "media"),
            "jeweller_token": "bible-replay", "maintenance_interval_seconds": 0,
            **({"llm_provider": "groq"} if conditions.get("llm") == "down" else {}),
            **conditions.get("settings", {}),
        })
        kwargs = {"llm": DownLLM()} if conditions.get("llm") == "down" else {}
        self.app = create_app(settings, **kwargs)
        stale = timedelta(days=7) if conditions.get("stale_rates") else timedelta()
        with make_session_factory(self.app.state.engine).begin() as s:
            seed(s, utcnow() - stale)
            if conditions.get("remove_stock"):
                s.query(PriceBook).filter(PriceBook.row_type == "stock_piece",
                                          PriceBook.piece_type == conditions["remove_stock"]).delete(synchronize_session=False)
        self.client = TestClient(self.app).__enter__()
        self.case_id = self.token = None
        self.view: dict = {}
        self.seen = 0
        self.said: list[str] = []
        self.meter, self.model_turns = ModelMeter(self.app), []
        self.transcript: list[dict] = []

    def close(self):
        self.client.__exit__(None, None, None)
        self.app.state.engine.dispose()

    def state(self) -> CaseState:
        with self.app.state.sessions() as s:
            return CaseState.model_validate(s.get(Case, self.case_id).state_json)

    def _new_outbound(self) -> list[dict]:
        if not self.case_id:
            return []
        view = self.client.get(f"/api/cases/{self.case_id}", headers={"X-Case-Token": self.token}).json()
        self.view = view
        out = [m for m in view["messages"] if m["direction"] == "out"]
        new, self.seen = out[self.seen:], len(out)
        return new

    def say(self, text: str, language: str | None = None, photo: str | None = None) -> list[dict]:
        self.said.append(text)
        self.meter.start(self.case_id)
        files = None
        if photo:  # a catalogue photo from the repository, sent with consent as the chat page does
            from app.seed_catalog import CATALOG, image_path
            path = Path(image_path(CATALOG[0][0]))
            files = {"image": (path.name, path.read_bytes(), "image/jpeg")}
        consent = {"consent": "true"} if photo else {}
        if self.case_id is None:
            data = {"text": text, **({"language": language} if language else {}), **consent}
            r = self.client.post("/api/cases", data=data, files=files)
        else:
            r = self.client.post(f"/api/cases/{self.case_id}/reply", data={"text": text, **consent}, files=files,
                                 headers={"X-Case-Token": self.token})
        if r.status_code != 200:
            raise Violation(f"HTTP {r.status_code} for {text!r}: {r.text[:200]}")
        body = r.json()
        before_id, self.case_id = self.case_id, body["case_id"]
        self.token = body.get("access_token", self.token)
        self.model_turns.append(self.meter.finish(self.case_id))
        return self._new_outbound()

    def jeweller(self, action: str) -> list[dict]:
        if action == "enter_rates":
            with self.app.state.sessions() as s:
                latest = {r.karat: str(r.rate_aed_per_g) for r in s.query(GoldRateLog).order_by(GoldRateLog.effective_at)}
            for karat in KARATS:
                r = self.client.post("/api/jeweller/rates", headers=JEWELLER,
                                     json={"karat": karat, "rate_aed_per_g": latest[karat]})
                if r.status_code != 200:
                    raise Violation(f"entering a rate failed: {r.text[:200]}")
        elif action == "reject":
            queue = self.client.get("/api/jeweller/queue", headers=JEWELLER).json()["pending"]
            if not queue:
                raise Violation("nothing is waiting for the jeweller's decision")
            r = self.client.post(f"/api/jeweller/quotes/{queue[0]['quote_id']}/reject", headers=JEWELLER,
                                 json={"reason": "not possible"})
            if r.status_code != 200:
                raise Violation(f"rejection failed: {r.text[:200]}")
        elif action == "approve":
            queue = self.client.get("/api/jeweller/queue", headers=JEWELLER).json()["pending"]
            if not queue:
                raise Violation("nothing is waiting for the jeweller's approval")
            quote = queue[0]
            r = self.client.post(f"/api/jeweller/quotes/{quote['quote_id']}/approve", headers=JEWELLER,
                                 json={"acknowledged": quote.get("flags", [])})
            if r.status_code != 200:
                raise Violation(f"approval failed: {r.text[:200]}")
        else:
            raise Violation(f"unknown jeweller action {action!r}")
        return self._new_outbound()

    def accept(self, which: str) -> list[dict]:
        """The customer taps Accept: on the newest acceptable quote, or the "first" one they were sent."""
        offered = self.view.get("acceptable_quotes") or []
        if not offered:
            raise Violation("there is no quote the customer can accept")
        ref = offered[0] if which == "first" else offered[-1]
        r = self.client.post(f"/api/cases/{self.case_id}/accept", params={"quote_id": ref}, headers={"X-Case-Token": self.token})
        if r.status_code != 200:
            raise Violation(f"accepting {ref} failed: {r.text[:200]}")
        return self._new_outbound()

    def until_quote(self, language: str | None) -> list[dict]:
        """Answer whatever is still asked, as a customer who wants a custom piece, until the jeweller has the quote."""
        answers = {"en": {"stock_choice": "A custom quote", "stock_pick": "None of these, a custom quote", "karat": "22k",
                          "colour": "yellow gold", "size": "size 7", "stone_type": "diamond", "stone_carat": "1 carat",
                          "budget_aed": "I do not have a fixed budget", "confirm": "yes, that's right", "piece_type": "ring"},
                   "ar": {"stock_choice": "عرض سعر مخصص", "stock_pick": "لا شيء منها، عرض مخصص", "karat": "عيار 22",
                          "colour": "ذهب أصفر", "size": "مقاس 7", "stone_type": "ألماس", "stone_carat": "1 قيراط",
                          "budget_aed": "ليس لدي ميزانية ثابتة", "confirm": "نعم، صحيح", "piece_type": "خاتم"}}[language or "en"]
        new: list[dict] = []
        for _ in range(10):
            state = self.state()
            if state.quote_status == "pending_approval":
                return new
            if not state.pending_fields or state.pending_fields[0] not in answers:
                break
            text = answers[state.pending_fields[0]]
            if state.confirming:
                text = "yes" if language != "ar" else "نعم"
            new = self.say(text, language)
        state = self.state()
        if state.quote_status != "pending_approval":
            raise Violation(f"no quote reached the jeweller: waiting on {state.pending_fields}, escalation {state.escalation}")
        return new

    # ------------------------------------------------------------ the invariants
    def allowed_numbers(self) -> set[Decimal]:
        from app.pricing.suggest import CARAT_OPTIONS_SHORT
        from app.pricing.types import Quote
        from app.numcheck.check import allowed_from_quote
        allowed: set[Decimal] = {Decimal(k) for k in KARATS} | {Decimal(c) for c in CARAT_OPTIONS_SHORT}
        for text in self.said:
            allowed |= set(extract_numbers(text))
        with self.app.state.sessions() as s:
            rates = [r.rate_aed_per_g for r in s.query(GoldRateLog)]
            allowed |= set(rates) | {abs(a - b) for a in rates for b in rates}
            from app.pricing.repo import load_price_book
            for row in load_price_book(s):
                for stone in row.stones or []:
                    if stone.carat_each is not None:
                        allowed.add(stone.carat_each)
            for q in s.query(QuoteRow).filter_by(case_id=self.case_id):
                allowed |= allowed_from_quote(Quote.model_validate(q.quote_json))
        state = self.state()
        spec = state.spec
        if spec:
            values = [spec.budget_aed.value, spec.size.value.number if spec.size.present else None,
                      *spec.size_candidates, *spec.carat_candidates, *spec.carat_range]
            for stone in spec.stones.value or []:
                values += [stone.carat_each, stone.count]
            allowed |= {Decimal(str(v)) for v in values if v is not None}
        for source in (state.suggestion or {}, {}):
            allowed |= {Decimal(str(source[k])) for k in ("carat", "total_low", "total_high") if k in source}
        allowed |= {Decimal(v) for v in state.budget_range_candidates}
        # the exact prices of the pieces on screen, as the pricing engine gave them
        for option in [*state.stock_options, *state.stock_option_queue, *(o for page in state.stock_offer_sets for o in page)]:
            if option.get("total") is not None:
                allowed.add(Decimal(str(option["total"])))
        allowed |= {Decimal(v) for v in state.tweak_options}
        if state.pending_multi_order:
            allowed |= {Decimal(state.pending_multi_order.count)}
        return allowed

    def invariants(self, text: str, before: CaseState | None, new: list[dict], expect: dict) -> list[str]:
        problems: list[str] = []
        state = self.state()
        bodies = " \n".join(m["body"] or "" for m in new)
        cards = [o for m in new if m["kind"] == "stock_options" for o in (m.get("options") or [])]
        if not new:
            return ["reply: the customer got no answer"]
        browsing = expect.get("browse", wants_to_browse(text))
        if browsing and not cards and not NO_CARDS_REASON.search(bodies):
            problems.append("browse: neither cards nor a specific reason")
        if CLAIMS_TO_SHOW.search(bodies) and not cards:
            problems.append("browse: claims to show pieces but shows none")
        has_budget = bool(state.spec and state.spec.budget_aed.present) or state.foreign_budget_currency_pending \
            or bool(state.budget_range_candidates)
        if CLAIMS_BUDGET.search(bodies) and not has_budget:
            problems.append("claims: speaks of the customer's budget, which was never given")
        earlier = [_question_core(m["body"]) for m in self.view.get("messages", [])
                   if m["direction"] == "out"][:-len(new)]
        for m in new:
            core = _question_core(m["body"] or "")
            # (a re-assessment after the karat changed, and "the jeweller already has it", are rightly said again)
            if (m["kind"] == "help" and "stone" in core.lower() and "pricing engine" not in core
                    and core in earlier[-3:]):
                problems.append(f"repeat: the same notice again, word for word: {core[:80]!r}")
        questions = [_question_core(m["body"]) for m in new if m["kind"] == "question"]
        previous = [_question_core(m["body"]) for m in self.view.get("messages", [])
                    if m["direction"] == "out" and m["kind"] == "question"][:-len(questions) or None]
        if questions and previous and questions[-1] == previous[-1]:
            problems.append(f"repeat: the same question again, word for word: {questions[-1][:80]!r}")
        spec = state.spec
        if spec and questions:
            for field in state.pending_fields:
                if field in QUESTION_FIELDS and field not in state.confirming:
                    attr = getattr(spec, field)
                    if attr.present and attr.confidence >= 0.75 and not attr.hedged:
                        problems.append(f"known: asks for {field}, already recorded as {attr.value}")
        allowed = self.allowed_numbers()
        for m in new:
            if m["kind"] in ("quote", "reprice"):
                continue
            unknown = [n for n in extract_numbers(m["body"] or "") if n not in allowed]
            if unknown:
                problems.append(f"numbers: {unknown} in {m['body'][:90]!r}")
        if state.language == "ar":
            for m in new:
                body = re.sub(r"SKU-\d+|Q-\d{4}-\d+|AED|\b[kK]\b", "", m["body"] or "")
                latin, arabic = len(re.findall(r"[A-Za-z]", body)), len(re.findall(r"[؀-ۿ]", body))
                if latin > arabic:
                    problems.append(f"language: answered in English: {body[:80]!r}")
        heard = " ".join(self.said).lower()
        for m in new:
            echo = re.match(r"(?:Got it|Updated):[^.]*?\b(yellow|white|rose) gold", m["body"] or "")
            if echo and echo.group(1) not in heard and not (echo.group(1) == "rose" and "pink" in heard):
                problems.append(f"claims: says back {echo.group(1)} gold, which the customer never named")
        if before is not None and not state.pending_fields[:1] in (["confirm"], ["pick_confirm"]):
            lang = "ar" if state.language == "ar" else "en"
            old = customer_facts(before.spec, lang, 0.75)
            now = customer_facts(state.spec, lang, 0.75)
            for field, (value, phrase) in now.items():
                if field in old and old[field][0] != value and field != "piece_type":
                    marker = re.sub(r"^(?:budget |ميزانية )", "", phrase)
                    if marker not in bodies and not any(m["kind"] in ("quote", "reprice") for m in new):
                        problems.append(f"ack: {field} changed to {phrase!r} without saying so")
        return problems

    # ------------------------------------------------------------ one scripted turn
    def turn(self, step: dict, language: str | None) -> list[str]:
        before = self.state() if self.case_id else None
        if "restart" in step:  # "Start a new request" in the chat: a fresh conversation
            self.case_id = self.token = None
            self.view, self.seen, self.said = {}, 0, []
            return []
        if "until_quote" in step:
            new, text, problems = self.until_quote(language), "[answers until the quote is with the jeweller]", []
        elif "accept" in step:
            new, text, problems = self.accept(step["accept"]), f"[accepts the {step['accept']} quote]", []
        elif "jeweller" in step:
            new = self.jeweller(step["jeweller"])
            text, problems = f"[jeweller: {step['jeweller']}]", []
        else:
            if "photo" in step:
                text = step.get("say", "")
                new = self.say(text, language, photo=step["photo"])
                problems = self.invariants(text, before, new, step.get("expect", {}))
                state = self.state()
                self.transcript.append({"customer": f"[photo] {text}", "assistant": [{"kind": m["kind"], "body": m["body"]} for m in new],
                                        "pending": state.pending_fields})
                problems += check_expectations(step.get("expect", {}), new, state, self.view)
                return [f"turn {len(self.transcript)} (photo {text[:40]!r}): {p}" for p in problems]
            if "chip" in step:
                chips = self.view.get("quick_replies", [])
                chip = next((c for c in chips if re.search(step["chip"], c["label"], re.I)), None)
                if chip is None:
                    raise Violation(f"no quick reply matching {step['chip']!r}; shown: {[c['label'] for c in chips]}")
                text = chip["value"]
            else:
                text = step["say"]
            new = self.say(text, language)
            problems = self.invariants(text, before, new, step.get("expect", {}))
        state = self.state()
        self.transcript.append({
            "customer": text,
            "assistant": [{"kind": m["kind"], "body": m["body"],
                           "cards": [{"sku": o["sku"], "price": o["price"]} for o in m.get("options") or []]} for m in new],
            "pending": state.pending_fields,
        })
        problems += check_expectations(step.get("expect", {}), new, state, self.view)
        return [f"turn {len(self.transcript)} ({text[:50]!r}): {p}" for p in problems]


def check_expectations(expect: dict, new: list[dict], state: CaseState, view: dict) -> list[str]:
    problems: list[str] = []
    bodies = " \n".join(m["body"] or "" for m in new)
    cards = [o for m in new if m["kind"] == "stock_options" for o in (m.get("options") or [])]
    if "cards" in expect:
        if expect["cards"] and not cards:
            problems.append("expected stock cards")
        if not expect["cards"] and cards:
            problems.append("expected no stock cards")
    if "priced" in expect and cards:
        priced = [c for c in cards if c.get("price")]
        if expect["priced"] and len(priced) != len(cards):
            problems.append("expected every card to carry a price")
        if not expect["priced"] and priced:
            problems.append("a price was shown although today's rate is missing")
    if "card_piece" in expect and cards:
        names = [c["name"] for c in cards]
        if not all(re.search(expect["card_piece"], n, re.I) for n in names):
            problems.append(f"cards are not all {expect['card_piece']}: {names}")
    if "cards_only" in expect:  # a karat and colour stated outright FILTER the pieces
        off = [c["name"] for c in cards if any(c.get(k) != v for k, v in expect["cards_only"].items())]
        if off or not cards:
            problems.append(f"cards that are not {expect['cards_only']}: {off}" if off else "expected stock cards")
    if expect.get("cards_mixed") and len({(c.get("karat"), c.get("colour")) for c in cards}) < 2:
        problems.append("a vague look at the stock was narrowed to a single karat and colour")
    if "chips" in expect:
        labels = [c["label"] for c in view.get("quick_replies") or []]
        if labels != expect["chips"]:
            problems.append(f"quick replies are {labels}, expected {expect['chips']}")
    for pattern in expect.get("includes", []):
        if not re.search(pattern, bodies, re.I):
            problems.append(f"missing {pattern!r} in {bodies[:200]!r}")
    for pattern in expect.get("excludes", []):
        if re.search(pattern, bodies, re.I):
            problems.append(f"contains forbidden {pattern!r}: {bodies[:200]!r}")
    spec = state.spec
    for field, wanted in expect.get("spec", {}).items():
        if field in ("stone", "carat"):
            centre = spec.centre_stone() if spec else None
            actual = None if centre is None else centre.type if field == "stone" else (
                None if centre.carat_each is None else str(centre.carat_each.normalize()))
        elif field == "size":
            actual = str(spec.size.value.number.normalize()) if spec and spec.size.present else None
        elif field == "size_deferred":
            actual = bool(spec and spec.size_deferred)
        else:
            attr = getattr(spec, field) if spec else None
            actual = None if attr is None or not attr.present else attr.value
            if isinstance(actual, Decimal):
                actual = int(actual)
        if actual != wanted:
            problems.append(f"spec {field} is {actual!r}, expected {wanted!r}")
    for field in expect.get("pending", []):
        if field not in state.pending_fields:
            problems.append(f"expected to be waiting on {field}, waiting on {state.pending_fields}")
    if "acceptable" in expect and len(view.get("acceptable_quotes") or []) != expect["acceptable"]:
        problems.append(f"{len(view.get('acceptable_quotes') or [])} quotes can be accepted, expected {expect['acceptable']}")
    if "can_reply" in expect and view.get("can_reply") != expect["can_reply"]:
        problems.append(f"can_reply is {view.get('can_reply')}, expected {expect['can_reply']}")
    if "quote_status" in expect and state.quote_status != expect["quote_status"]:
        problems.append(f"quote status {state.quote_status!r}, expected {expect['quote_status']!r}")
    if "waiting" in expect and view.get("waiting") != expect["waiting"]:
        problems.append(f"waiting on {view.get('waiting')!r}, expected {expect['waiting']!r}")
    return problems


def run_conversation(settings, scenario: dict, root: Path, *, offline: bool = False) -> dict:
    conditions = {**scenario.get("conditions", {}), **({"llm": "down"} if offline else {})}
    session = Session(settings, conditions, root)
    failures: list[str] = []
    try:
        for step in scenario["turns"]:
            failures += session.turn(step, scenario.get("language"))
    except Violation as exc:
        failures.append(str(exc))
    except Exception as exc:  # a crash is a failure of the scenario, reported with the rest
        failures.append(f"harness/app exception: {type(exc).__name__}: {exc}")
    finally:
        model = model_totals(session.model_turns)
        session.close()
    return {"degraded_turns": model["degraded_turns"], "model": model, "id": scenario["id"], "category": scenario["category"], "conditions": conditions,
            "transcript": session.transcript, "passed": not failures,
            "reason": "; ".join(failures) if failures else "every turn met its expectations and all invariants"}
