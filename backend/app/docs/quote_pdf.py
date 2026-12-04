"""Quote PDF (English or Arabic).

Plugged into ``send_quote`` as ``ctx.pdf_renderer``. Returns ``(path, text)`` where ``text`` is every string
drawn on the page; send_quote runs the number check on it and blocks the send on any mismatch. All numbers
come from the stored pricing Quote. Labels contain no digits.

Arabic layout: each Arabic phrase and each number/Latin run is drawn as its own positioned token, right to left
in logical order. Running a whole mixed line through a bidi algorithm scrambles things like "14K" and "5%"
(they come out as "K14" and "%5"), which is unacceptable next to a price. Numbers in the PDF use Western digits and
ASCII separators in both languages: with common fonts the Arabic thousands and decimal separators both look like a
comma, which is ambiguous for money. Chat messages keep Arabic-Indic digits.

Arabic needs a TrueType font with Arabic glyphs (auto-detected: Arial/Tahoma/Noto/DejaVu, or QIRAT_PDF_FONT).
Without one the PDF is produced in English instead of with broken glyphs.
"""
from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from app.messages.templates import COLOURS, PIECES
from app.numcheck.format import format_amount, format_number
from app.pricing.types import LineCode, Quote, QuoteKind
from app.spec.schema import Spec

UNPRICED_FLAGS = {"photo_side_stones_unpriced", "side_stones_unpriced"}
NUM_LANG = "en"  # numbers always Western digits in the PDF

LABELS = {
    "en": {
        "title": "Quotation", "ref": "Quote", "date": "Prepared on", "valid": "Valid until",
        "item": "Item", "amount": "Amount (AED)", "basis": "Basis", "total": "Total including VAT",
        "est_total": "Estimated total including VAT", "piece": "Piece",
        "exact": "This is an exact price for a piece in stock.",
        "estimate": "This is an estimate. The final weight and price are confirmed by our jeweller.",
        "rate_note": "Priced at the gold rate of the day, as logged by the shop.",
        "unpriced1": "Small stones that are not fully specified (for example a halo seen in your photo) are not included in this price.",
        "unpriced2": "Our jeweller will confirm their type and size and price them separately.",
        "illus": "Illustration only: not the final piece.",
        "view_title": "Design illustration · front, side and top views",
        "metal": "gold", "making": "Making charge", "stone": "Stones", "vat": "VAT",
        "to": "to", "grams": "g", "rate": "Gold rate", "karat_word": "",
    },
    "ar": {
        "title": "عرض سعر", "ref": "المرجع", "date": "تاريخ الإعداد:", "valid": "صالح حتى:",
        "item": "البند", "amount": "المبلغ (درهم)", "basis": "الأساس", "total": "الإجمالي شاملاً الضريبة",
        "est_total": "الإجمالي التقديري شاملاً الضريبة", "piece": "القطعة:",
        "exact": "هذا سعر نهائي لقطعة متوفرة في المخزون.",
        "estimate": "هذا سعر تقديري. يؤكد الصائغ الوزن والسعر النهائي.",
        "rate_note": "السعر محسوب بسعر الذهب اليومي المسجل لدى المحل.",
        "unpriced1": "الأحجار الصغيرة غير المحددة بالكامل (مثل الهالة الظاهرة في صورتك) غير مشمولة في هذا السعر.",
        "unpriced2": "سيؤكد الصائغ نوعها وحجمها ويسعّرها بشكل منفصل.",
        "illus": "الصورة للتوضيح فقط وليست القطعة النهائية.",
        "view_title": "رسم توضيحي للتصميم · من الأمام والجانب والأعلى",
        "metal": "ذهب عيار", "making": "أجور الصياغة", "stone": "الأحجار", "vat": "ضريبة القيمة المضافة",
        "to": "إلى", "grams": "جرام", "rate": "سعر الذهب:", "karat_word": "عيار",
    },
}

_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\tahoma.ttf",
    "/Library/Fonts/Arial Unicode.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans.ttf",
]

Token = tuple[str, bool]  # (text, is_ltr): ltr tokens are numbers/Latin and are never reshaped


def find_font(configured: str | None) -> str | None:
    for c in ([configured] if configured else []) + _FONT_CANDIDATES:
        if c and Path(c).is_file():
            return c
    return None


def _shape(text: str) -> str:
    import arabic_reshaper
    from bidi.algorithm import get_display
    return get_display(arabic_reshaper.reshape(text))


def amount_tokens(low, high, lang: str) -> list[Token]:
    lo, hi = format_amount(low, NUM_LANG), format_amount(high, NUM_LANG)
    if low == high:
        return [(lo, True)]
    return [(lo, True), (LABELS[lang]["to"], lang == "en"), (hi, True)]


def line_label_tokens(line, quote: Quote, lang: str) -> list[Token]:
    L, karat = LABELS[lang], format_number(quote.karat, NUM_LANG)
    if line.code is LineCode.METAL:
        return [(f"{karat}K {L['metal']}", True)] if lang == "en" else [(L["metal"], False), (karat, True)]
    if line.code is LineCode.MAKING:
        return [(L["making"], lang == "en")]
    if line.code is LineCode.STONE:
        return [(line.label if lang == "en" else L["stone"], lang == "en")]
    pct = format_number(quote.vat_rate * 100, NUM_LANG) + "%"
    return [(f"{L['vat']} {pct}", True)] if lang == "en" else [(L["vat"], False), (pct, True)]


def line_basis_tokens(line, quote: Quote, lang: str) -> list[Token]:
    if lang == "en":
        return [(line.formula, True)]
    if line.code is LineCode.METAL:
        lo, hi = format_number(quote.weight_low_g, NUM_LANG), format_number(quote.weight_high_g, NUM_LANG)
        w: list[Token] = [(lo, True)] if lo == hi else [(lo, True), (LABELS[lang]["to"], False), (hi, True)]
        return [*w, (LABELS[lang]["grams"], False), ("x", True), (format_amount(quote.gold_rate_aed_per_g, NUM_LANG), True)]
    return []


def render_quote_pdf(ctx, row, quote: Quote, lang: str):
    """Returns (pdf_path, text_on_page)."""
    s = ctx.settings
    font_path = find_font(s.pdf_font_path)
    if lang == "ar" and font_path is None:
        lang = "en"  # no Arabic-capable font: English is better than broken glyphs
    font = "Helvetica"
    if font_path:
        try:
            if "QiratFont" not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont("QiratFont", font_path))
            font = "QiratFont"
        except Exception:
            lang = "en"
    rtl = lang == "ar"
    L = LABELS[lang]
    spec = Spec.model_validate(row.spec_json) if row.spec_json else Spec()

    out_dir = Path(ctx.media_dir) / "quotes"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{uuid.uuid4().hex}.pdf"
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setTitle(f"{L['title']} {row.id}")
    c.setAuthor(s.shop_name)
    W, H = A4
    left, right = 20 * mm, W - 20 * mm
    texts: list[str] = []

    def put(tokens: list[Token], x: float, y: float, size: int = 10, anchor: str = "left", grey: bool = False) -> None:
        """Draw a cell. ``x`` is its left or right edge (``anchor``). In RTL the tokens run right to left in
        logical order; Arabic tokens are shaped on their own, number/Latin tokens are drawn as-is."""
        tokens = [t for t in tokens if t[0]]
        if not tokens:
            return
        texts.append(" ".join(t[0] for t in tokens))
        shown = [(t if is_ltr or not rtl else _shape(t), is_ltr) for t, is_ltr in tokens]
        gap = pdfmetrics.stringWidth(" ", font, size)
        widths = [pdfmetrics.stringWidth(t, font, size) for t, _ in shown]
        total = sum(widths) + gap * (len(shown) - 1)
        lx = x if anchor == "left" else x - total
        c.setFont(font, size)
        c.setFillGray(0.4 if grey else 0)
        if rtl:
            cur = lx + total
            for (t, _), w in zip(shown, widths):
                cur -= w
                c.drawString(cur, y, t)
                cur -= gap
        else:
            cur = lx
            for (t, _), w in zip(shown, widths):
                c.drawString(cur, y, t)
                cur += w + gap

    def ar(text: str) -> Token:
        return (text, lang == "en")  # in the English PDF every token is plain left-to-right text

    now = ctx.now()
    edge, edge_anchor = (right, "right") if rtl else (left, "left")  # where reading starts
    y = H - 25 * mm
    put([(s.shop_name, True)], edge, y, 16, edge_anchor)
    y -= 10 * mm
    put([ar(L["title"]), ar(L["ref"]), (row.id, True)], edge, y, 13, edge_anchor)
    y -= 6 * mm
    put([ar(L["date"]), (now.date().isoformat(), True), ar(L["valid"]),
         ((now + timedelta(days=s.quote_valid_days)).date().isoformat(), True)], edge, y, 9, edge_anchor, grey=True)
    y -= 9 * mm
    piece = PIECES[lang].get(spec.piece_type.value or "other", PIECES[lang]["other"])
    colour = COLOURS[lang].get(spec.colour.value or "", "")
    karat = format_number(quote.karat, NUM_LANG)
    if rtl:
        put([ar(L["piece"]), ar(f"{piece} {colour}".strip()), ar(L["karat_word"]), (karat, True)], edge, y, 11,
            edge_anchor)
    else:
        put([(f"{L['piece']}: {karat}K {colour} {piece}".replace("  ", " "), True)], edge, y, 11, edge_anchor)
    y -= 10 * mm

    # table columns: item | amount | basis
    if rtl:
        item_x, amt_x, basis_x = right, right - 62 * mm, right - 112 * mm
        item_a = amt_a = basis_a = "right"
    else:
        item_x, amt_x, basis_x = left, left + 95 * mm, left + 105 * mm
        item_a, amt_a, basis_a = "left", "right", "left"
    put([ar(L["item"])], item_x, y, 9, item_a, grey=True)
    put([ar(L["amount"])], amt_x, y, 9, amt_a, grey=True)
    put([ar(L["basis"])], basis_x, y, 9, basis_a, grey=True)
    y -= 3 * mm
    c.line(left, y, right, y)
    y -= 6 * mm
    for ln in quote.lines:
        put(line_label_tokens(ln, quote, lang), item_x, y, 10, item_a)
        put(amount_tokens(ln.low, ln.high, lang), amt_x, y, 10, amt_a)
        put(line_basis_tokens(ln, quote, lang), basis_x, y, 8, basis_a, grey=True)
        y -= 7 * mm
    c.line(left, y + 3 * mm, right, y + 3 * mm)
    y -= 3 * mm
    put([ar(L["total"] if quote.kind is QuoteKind.EXACT else L["est_total"])], item_x, y, 11, item_a)
    # the total sits at the far edge: a range in the amount column would run into the total label
    put(amount_tokens(quote.total_low, quote.total_high, lang), left if rtl else right, y, 12, "left" if rtl else "right")
    y -= 12 * mm
    put([ar(L["exact"] if quote.kind is QuoteKind.EXACT else L["estimate"])], edge, y, 9, edge_anchor)
    if UNPRICED_FLAGS & set(row.flags_json or []):
        # the console says so; the customer's copy must too: a quote for a piece without its halo, in writing
        y -= 5 * mm
        put([ar(L["unpriced1"])], edge, y, 9, edge_anchor)
        y -= 5 * mm
        put([ar(L["unpriced2"])], edge, y, 9, edge_anchor)
    y -= 5 * mm
    put([ar(L["rate_note"])], edge, y, 9, edge_anchor, grey=True)
    y -= 5 * mm
    put([ar(L["rate"]), (format_amount(quote.gold_rate_aed_per_g, NUM_LANG), True)], edge, y, 9, edge_anchor, grey=True)
    y -= 5 * mm
    put([(f"{row.id} / {quote.gold_rate_id}", True)], edge, y, 7, edge_anchor, grey=True)  # ids: ignored by the check

    c.showPage()
    prev = row.preview_json or {}
    img = prev.get("image_path")
    if img and Path(img).is_file() and Path(img).suffix.lower() in (".png", ".jpg", ".jpeg"):
        try:
            put([ar(L["view_title"])], left, H - 25 * mm, 13)
            c.drawImage(img, left, H - 115 * mm, width=170 * mm, height=68 * mm, preserveAspectRatio=True)
            put([ar(L["illus"])], left, 28 * mm, 9, grey=True)
        except Exception:
            pass  # a bad image must not block the quote
    c.showPage()
    c.save()
    return str(path), "\n".join(texts)
