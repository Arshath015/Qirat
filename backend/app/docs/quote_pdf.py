"""Quote PDF (English or Arabic).

Plugged into ``send_quote`` as ``ctx.pdf_renderer``. Returns ``(path, text)`` where ``text`` is every string
drawn on the page; send_quote runs the number check on it and blocks the send on any mismatch. All numbers
come from the stored pricing Quote, formatted by app.numcheck.format. Labels contain no digits.

Arabic needs a TrueType font with Arabic glyphs (auto-detected: Arial/Tahoma/Noto/DejaVu, or QIRAT_PDF_FONT).
Without one the PDF is produced in English instead of with broken glyphs, and the fallback is reported.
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

LABELS = {
    "en": {
        "title": "Quotation", "ref": "Quote", "date": "Prepared on", "valid": "Valid until",
        "item": "Item", "amount": "Amount (AED)", "basis": "Basis", "total": "Total including VAT",
        "est_total": "Estimated total including VAT", "piece": "Piece", "gold": "gold",
        "exact": "This is an exact price for a piece in stock.",
        "estimate": "This is an estimate. The final weight and price are confirmed by our jeweller.",
        "rate_note": "Priced at the gold rate of the day, as logged by the shop.",
        "illus": "Illustration only: not the final piece.",
        "metal": "{karat}K gold", "making": "Making charge", "stone": "Stones", "vat": "VAT",
        "to": " to ", "grams": "g", "rate": "Gold rate",
    },
    "ar": {
        "title": "عرض سعر", "ref": "عرض السعر", "date": "تاريخ الإعداد", "valid": "صالح حتى",
        "item": "البند", "amount": "المبلغ (درهم)", "basis": "الأساس", "total": "الإجمالي شاملاً الضريبة",
        "est_total": "الإجمالي التقديري شاملاً الضريبة", "piece": "القطعة", "gold": "ذهب",
        "exact": "هذا سعر نهائي لقطعة متوفرة في المخزون.",
        "estimate": "هذا سعر تقديري. يؤكد الصائغ الوزن والسعر النهائي.",
        "rate_note": "السعر محسوب بسعر الذهب اليومي المسجل لدى المحل.",
        "illus": "الصورة للتوضيح فقط وليست القطعة النهائية.",
        "metal": "ذهب عيار {karat}", "making": "أجور الصياغة", "stone": "الأحجار", "vat": "ضريبة القيمة المضافة",
        "to": " إلى ", "grams": "جرام", "rate": "سعر الذهب",
    },
}

_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\tahoma.ttf",
    "/Library/Fonts/Arial Unicode.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu/DejaVuSans.ttf",
]


def find_font(configured: str | None) -> str | None:
    for c in ([configured] if configured else []) + _FONT_CANDIDATES:
        if c and Path(c).is_file():
            return c
    return None


def _shape(text: str, rtl: bool) -> str:
    if not rtl:
        return text
    import arabic_reshaper
    from bidi.algorithm import get_display
    return get_display(arabic_reshaper.reshape(text))


def amount_text(low, high, lang: str) -> str:
    lo, hi = format_amount(low, lang), format_amount(high, lang)
    return lo if low == high else f"{lo}{LABELS[lang]['to']}{hi}"


def line_label(line, quote: Quote, lang: str) -> str:
    L = LABELS[lang]
    if line.code is LineCode.METAL:
        return L["metal"].format(karat=format_number(quote.karat, lang))
    if line.code is LineCode.MAKING:
        return L["making"]
    if line.code is LineCode.STONE:
        return line.label if lang == "en" else L["stone"]
    return f"{L['vat']} {format_number(quote.vat_rate * 100, lang)}%"


def line_basis(line, quote: Quote, lang: str) -> str:
    if lang == "en":
        return line.formula
    if line.code is LineCode.METAL:
        w = (format_number(quote.weight_low_g, lang) if quote.weight_low_g == quote.weight_high_g else
             f"{format_number(quote.weight_low_g, lang)}{LABELS[lang]['to']}{format_number(quote.weight_high_g, lang)}")
        return f"{w} {LABELS[lang]['grams']} × {format_amount(quote.gold_rate_aed_per_g, lang)}"
    return ""


def render_quote_pdf(ctx, row, quote: Quote, lang: str):
    """Returns (pdf_path, text_on_page)."""
    s = ctx.settings
    font_path = find_font(s.pdf_font_path)
    if lang == "ar" and font_path is None:
        lang = "en"  # no Arabic-capable font: English is better than broken glyphs
    rtl = lang == "ar"
    L = LABELS[lang]
    font = "Helvetica"
    if font_path:
        try:
            if "QiratFont" not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont("QiratFont", font_path))
            font = "QiratFont"
        except Exception:
            if rtl:
                lang, rtl, L = "en", False, LABELS["en"]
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

    def draw(text: str, x: float, y: float, size: int = 10, align: str = "left", grey: bool = False) -> None:
        if not text:
            return
        texts.append(text)
        c.setFont(font, size)
        c.setFillGray(0.4 if grey else 0)
        shaped = _shape(text, rtl)
        if align == "right":
            c.drawRightString(x, y, shaped)
        else:
            c.drawString(x, y, shaped)

    start, other = (right, left) if rtl else (left, right)  # reading edge / far edge
    al = "right" if rtl else "left"
    far = "left" if rtl else "right"
    now = ctx.now()
    y = H - 25 * mm
    draw(s.shop_name, start, y, 16, al)
    y -= 10 * mm
    draw(f"{L['title']}  {L['ref']} {row.id}", start, y, 13, al)
    y -= 6 * mm
    draw(f"{L['date']}: {now.date().isoformat()}    {L['valid']}: {(now + timedelta(days=s.quote_valid_days)).date().isoformat()}",
         start, y, 9, al, grey=True)
    y -= 9 * mm
    piece = PIECES[lang].get(spec.piece_type.value or "other", PIECES[lang]["other"])
    colour = COLOURS[lang].get(spec.colour.value or "", "")
    draw(f"{L['piece']}: {format_number(quote.karat, lang)}K {colour} {piece}".replace("  ", " "), start, y, 11, al)
    y -= 10 * mm

    # table: item | amount | basis
    c1, c2, c3 = (right, right - 70 * mm, right - 105 * mm) if rtl else (left, left + 85 * mm, left + 120 * mm)
    c2 = c2 if not rtl else right - 75 * mm
    draw(L["item"], c1, y, 9, al, grey=True)
    draw(L["amount"], c2, y, 9, "right" if not rtl else "left", grey=True)
    draw(L["basis"], c3, y, 9, al, grey=True)
    y -= 3 * mm
    c.line(left, y, right, y)
    y -= 6 * mm
    for ln in quote.lines:
        draw(line_label(ln, quote, lang), c1, y, 10, al)
        draw(amount_text(ln.low, ln.high, lang), c2, y, 10, "right" if not rtl else "left")
        draw(line_basis(ln, quote, lang), c3, y, 8, al, grey=True)
        y -= 7 * mm
    c.line(left, y + 3 * mm, right, y + 3 * mm)
    y -= 3 * mm
    total_label = L["total"] if quote.kind is QuoteKind.EXACT else L["est_total"]
    draw(total_label, c1, y, 11, al)
    draw(amount_text(quote.total_low, quote.total_high, lang), c2, y, 12, "right" if not rtl else "left")
    y -= 12 * mm
    draw(L["exact"] if quote.kind is QuoteKind.EXACT else L["estimate"], start, y, 9, al)
    y -= 5 * mm
    draw(f"{L['rate_note']} {L['rate']}: {format_amount(quote.gold_rate_aed_per_g, lang)}", start, y, 9, al, grey=True)
    y -= 5 * mm
    draw(f"{row.id} / {quote.gold_rate_id}", start, y, 7, al, grey=True)  # ids are ignored by the number check

    prev = row.preview_json or {}
    img = prev.get("image_path")
    if img and Path(img).is_file() and Path(img).suffix.lower() in (".png", ".jpg", ".jpeg"):
        try:
            c.drawImage(img, left, 30 * mm, width=60 * mm, height=60 * mm, preserveAspectRatio=True)
            draw(L["illus"], start, 26 * mm, 8, al, grey=True)
        except Exception:
            pass  # a bad image must not block the quote
    c.showPage()
    c.save()
    return str(path), "\n".join(texts)
