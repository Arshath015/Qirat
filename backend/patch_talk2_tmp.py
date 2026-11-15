import pathlib


def edit(path, pairs):
    p = pathlib.Path(path)
    s = p.read_text(encoding="utf-8")
    for old, new in pairs:
        assert old in s, f"{path}: missing {old[:70]!r}"
        s = s.replace(old, new, 1)
    p.write_text(s, encoding="utf-8")


edit("app/llm/base.py", [
    ('''    def generate_json(self, system: str, user: str, *, model: str | None = None,
                      image: bytes | None = None, image_mime: str = "image/jpeg") -> str:''',
     '''    def generate_json(self, system: str, user: str, *, model: str | None = None,
                      image: bytes | None = None, image_mime: str = "image/jpeg",
                      temperature: float | None = None) -> str:'''),
])
edit("app/llm/fake.py", [
    ('def generate_json(self, system, user, *, model=None, image=None, image_mime="image/jpeg"):',
     'def generate_json(self, system, user, *, model=None, image=None, image_mime="image/jpeg", temperature=None):'),
])
edit("app/llm/groq.py", [
    ('def generate_json(self, system, user, *, model=None, image=None, image_mime="image/jpeg"):',
     'def generate_json(self, system, user, *, model=None, image=None, image_mime="image/jpeg", temperature=None):'),
    ('''        return self._post(self._base(model or self.s.llm_primary_model, system, user, json_mode=True, temperature=0))''',
     '''        return self._post(self._base(model or self.s.llm_primary_model, system, user, json_mode=True,
                                     temperature=0 if temperature is None else temperature))'''),
])
edit("app/llm/talk.py", [
    # "one" is a pronoun far more often than a quantity ("a different one"); digits and the other number words stay banned
    ('r"\\b(zero|one|two|three|', 'r"\\b(zero|two|three|'),
    ('''        raw = llm.generate_json(SYSTEM.format(language=LANG_NAME.get(lang, "English")), user,
                                model=settings.llm_primary_model)''',
     '''        raw = llm.generate_json(SYSTEM.format(language=LANG_NAME.get(lang, "English")), user,
                                model=settings.llm_primary_model, temperature=0.5)'''),
    ('''"(2) Keep every {{placeholder}} "
    "from the draft exactly as written, in curly braces. Never write any number, digit, amount or number word yourself. "''',
     '''"(2) Keep every {{placeholder}} "
    "from the draft exactly as written, in curly braces. Never write any number, digit, amount or number word yourself. "
    "You MAY use an optional placeholder (listed under optional) to acknowledge something the customer told us, such as their "
    "own budget. "'''),
    ('''    "Rewrite it so it reads like a warm, natural, professional human reply to what the "
    "customer just said, in {language}. No emojis, not salesy, no filler. "''',
     '''    "Rewrite it so it reads like a warm, natural, professional human reply to what the "
    "customer just said, in {language}: briefly acknowledge what they asked for when it is relevant (their piece, a smaller "
    "stone, their budget), then continue with the draft's content in your own words. Vary your phrasing; never sound like a "
    "form. No emojis, not salesy, no filler. "'''),
    ('''            allowed_numbers: Iterable[Decimal] = (), draft: str | None = None) -> Composed:''',
     '''            allowed_numbers: Iterable[Decimal] = (), draft: str | None = None,
            optional: Iterable[str] = ()) -> Composed:'''),
    ('''        "must_include": sorted(required),''',
     '''        "must_include": sorted(required),
        "optional": sorted(set(optional)),'''),
])
edit("app/messages/speak.py", [
    ('''               customer_said: str | None = None, required: Iterable[str] | None = None) -> Composed:
    """Several template parts said as ONE message''',
     '''               customer_said: str | None = None, required: Iterable[str] | None = None,
               extra_slots: dict | None = None) -> Composed:
    """Several template parts said as ONE message'''),
    ('''    if required is not None:
        req = set(required)''',
     '''    if required is not None:
        req = set(required)
    optional: set[str] = set()
    for k, v in T.format_vars(lang, **(extra_slots or {})).items():
        if k not in slots:  # offered, never required: lets the wording acknowledge the customer's own figures
            slots[k] = v
            optional.add(k)'''),
    ("allowed_numbers=allowed, draft=draft)", "allowed_numbers=allowed, draft=draft, optional=optional)"),
])
edit("app/tools/impl.py", [
    ('''    composed = speak_many(ctx, parts, inp.language, purpose="ask the customer these questions in one friendly message",
                          facts=_facts(inp.spec, chosen), customer_said=inp.customer_said)''',
     '''    extra = {"budget": inp.spec.budget_aed.value} if inp.spec.budget_aed.present else None
    composed = speak_many(ctx, parts, inp.language, purpose="ask the customer these questions in one friendly message",
                          facts=_facts(inp.spec, chosen), customer_said=inp.customer_said, extra_slots=extra)'''),
])
print("ok")
