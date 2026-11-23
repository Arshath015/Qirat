import { useEffect, useRef, useState } from "react";
import { ApiError, Json, customerApi } from "../api";
import Icon from "./Icon";

type Piece = "ring" | "bangle";

const COPY = {
  en: {
    ring: {
      title: "Find your ring size", a: "I have a ring", b: "Measure my finger",
      aHelp: "Lay a ring you already wear on the screen. Slide until the circle matches the inside edge of the ring.",
      bHelp: "Wrap a strip of paper or a thread around the base of your finger, mark where it overlaps, lay it flat and measure the length in millimetres.",
      bLabel: "Length around your finger (mm)", result: (r: Json) => `Ring size ${r.us}`, detail: (r: Json) => `Inside diameter ${r.diameter_mm} mm · ${r.circumference_mm} mm round`, use: (r: Json) => `My ring size is ${r.us}`,
    },
    bangle: {
      title: "Find your bangle size", a: "I have a bangle", b: "Measure my hand",
      aHelp: "Lay a bangle you already wear on the screen. Slide until the circle matches the inside edge of the bangle.",
      bHelp: "Bring your thumb and little finger together and wrap a strip of paper or thread round the widest part of your hand. Mark where it overlaps and measure the length in millimetres.",
      bLabel: "Length around your hand (mm)", result: (r: Json) => `Bangle size ${r.size_in}`, detail: (r: Json) => `Inside diameter ${r.size_mm} mm (${r.size_in} inch)`, use: (r: Json) => `My bangle size is ${r.size_in}`,
    },
    calibrate: "Step 1 of 2. Hold a bank card to the screen and slide until the grey box is exactly as wide as the card.", cardWidth: "Card width", next: "Next", recal: "Re-check the card width",
    diameter: "Inside diameter (mm)", use: "Use this size", later: "I'll decide later", close: "Close", checking: "Calculating…",
    laterText: "I don't know my size, I will decide later", laterNote: "No problem. The jeweller will confirm your size before the piece is made.",
  },
  ar: {
    ring: {
      title: "اعرف مقاس خاتمك", a: "لدي خاتم", b: "قياس إصبعي",
      aHelp: "ضع خاتماً ترتديه على الشاشة، ثم حرّك المؤشر حتى تطابق الدائرة الحافة الداخلية للخاتم.",
      bHelp: "لفّ شريطاً من الورق أو خيطاً حول أسفل الإصبع، وعلّم موضع التقاء الطرفين، ثم افرده وقس طوله بالمليمتر.",
      bLabel: "الطول حول الإصبع (مم)", result: (r: Json) => `مقاس الخاتم ${r.us}`, detail: (r: Json) => `القطر الداخلي ${r.diameter_mm} مم · المحيط ${r.circumference_mm} مم`, use: (r: Json) => `مقاس خاتمي ${r.us}`,
    },
    bangle: {
      title: "اعرف مقاس إسورتك", a: "لدي إسورة", b: "قياس يدي",
      aHelp: "ضع إسورة ترتديها على الشاشة، ثم حرّك المؤشر حتى تطابق الدائرة الحافة الداخلية للإسورة.",
      bHelp: "قرّب الإبهام من الخنصر ولفّ شريطاً من الورق أو خيطاً حول أعرض جزء في يدك، وعلّم موضع التقاء الطرفين وقس طوله بالمليمتر.",
      bLabel: "الطول حول اليد (مم)", result: (r: Json) => `مقاس الإسورة ${r.size_in}`, detail: (r: Json) => `القطر الداخلي ${r.size_mm} مم (${r.size_in} إنش)`, use: (r: Json) => `مقاس إسورتي ${r.size_in}`,
    },
    calibrate: "الخطوة 1 من 2. ضع بطاقة بنكية على الشاشة وحرّك المؤشر حتى يصبح المربع الرمادي بعرض البطاقة تماماً.", cardWidth: "عرض البطاقة", next: "التالي", recal: "إعادة ضبط عرض البطاقة",
    diameter: "القطر الداخلي (مم)", use: "استخدم هذا المقاس", later: "سأحدده لاحقاً", close: "إغلاق", checking: "جارٍ الحساب…",
    laterText: "لا أعرف مقاسي، سأحدده لاحقاً", laterNote: "لا مشكلة. سيؤكد الصائغ مقاسك قبل تصنيع القطعة.",
  },
} as const;

const CARD_MM = { w: 85.6, h: 53.98 };  // an ISO bank card
const RANGE: Record<Piece, { min: number; max: number; start: number; step: number }> = {
  ring: { min: 13, max: 24, start: 17, step: 0.1 },
  bangle: { min: 50, max: 80, start: 62, step: 0.5 },
};

/** A bottom sheet in the chat that finds a ring or bangle size from what can be measured at home. */
export default function SizeFinder({ piece, lang, onUse, onLater, onClose }:
  { piece: Piece; lang: "en" | "ar"; onUse: (text: string) => void; onLater: (text: string) => void; onClose: () => void }) {
  const c = COPY[lang];
  const p = c[piece];
  const [method, setMethod] = useState<"a" | "b">("a");
  const [step, setStep] = useState<1 | 2>(1);  // 1: match a real bank card (so millimetres are true on this screen), 2: match the ring
  const [cardPx, setCardPx] = useState(324);  // 85.6 mm at a typical 96 dpi screen; the customer matches it to a real card
  const [dia, setDia] = useState(RANGE[piece].start);
  const [wrap, setWrap] = useState("");
  const [result, setResult] = useState<Json | null>(null);
  const [err, setErr] = useState("");
  const pxPerMm = cardPx / CARD_MM.w;
  const sheet = useRef<HTMLDivElement>(null);
  useEffect(() => { if (sheet.current) sheet.current.scrollTop = 0; }, [method, step]);  // a new step starts at the top of the sheet

  useEffect(() => {
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onClose]);

  // the size is always computed by the server (one set of tables for the chat, the API and typed millimetres)
  useEffect(() => {
    let live = true;
    const q = method === "a" ? { diameter_mm: dia } : { [piece === "ring" ? "circumference_mm" : "hand_circumference_mm"]: Number(wrap) };
    if (method === "b" && !(Number(wrap) > 0)) { setResult(null); setErr(""); return; }
    const timer = setTimeout(() => {
      customerApi.sizing(piece, q)
        .then((r) => { if (live) { setResult(r); setErr(""); } })
        .catch((e) => { if (live) { setResult(null); setErr(e instanceof ApiError ? e.message : "Could not work out the size."); } });
    }, 200);
    return () => { live = false; clearTimeout(timer); };
  }, [method, dia, wrap, piece]);

  const r = RANGE[piece];
  const circle = Math.min(dia * pxPerMm, 330);
  return (
    <div className="size-back" role="presentation" onClick={onClose}>
      <div ref={sheet} className="size-sheet" role="dialog" aria-modal="true" aria-label={p.title} dir={lang === "ar" ? "rtl" : "ltr"} lang={lang} onClick={(e) => e.stopPropagation()}>
        <header>
          <h2>{p.title}</h2>
          <button type="button" className="wa-iconbtn" aria-label={c.close} onClick={onClose}><Icon name="x" /></button>
        </header>
        <div className="size-tabs" role="tablist">
          <button type="button" role="tab" aria-selected={method === "a"} className={method === "a" ? "on" : ""} onClick={() => { setMethod("a"); }}>{p.a}</button>
          <button type="button" role="tab" aria-selected={method === "b"} className={method === "b" ? "on" : ""} onClick={() => setMethod("b")}>{p.b}</button>
        </div>

        {method === "a" && step === 1 ? (
          <div className="size-body">
            <p className="size-help">{c.calibrate}</p>
            <div className="size-card" style={{ width: cardPx, height: cardPx * (CARD_MM.h / CARD_MM.w) }} aria-hidden="true" />
            <label className="size-slider">{c.cardWidth}
              <input type="range" aria-label={c.cardWidth} min={240} max={340} step={1} value={cardPx} onChange={(e) => setCardPx(Number(e.target.value))} />
            </label>
            <button type="button" className="size-use" onClick={() => setStep(2)}>{c.next}</button>
          </div>
        ) : method === "a" ? (
          <div className="size-body">
            <p className="size-help">{p.aHelp}</p>
            <div className="size-stage"><div className="size-circle" style={{ width: circle, height: circle }} aria-hidden="true" /></div>
            <label className="size-slider">{c.diameter}: <strong>{dia.toFixed(r.step < 1 ? 1 : 0)}</strong>
              <input type="range" aria-label={c.diameter} min={r.min} max={r.max} step={r.step} value={dia} onChange={(e) => setDia(Number(e.target.value))} />
            </label>
            <button type="button" className="size-link" onClick={() => setStep(1)}>{c.recal}</button>
          </div>
        ) : (
          <div className="size-body">
            <p className="size-help">{p.bHelp}</p>
            <label className="field size-field">{p.bLabel}
              <input inputMode="decimal" value={wrap} onChange={(e) => setWrap(e.target.value.replace(/[^\d.]/g, ""))} placeholder={piece === "ring" ? "54" : "190"} />
            </label>
          </div>
        )}

        {(method === "b" || step === 2) && <div className="size-result" aria-live="polite">
          {result ? <><strong>{p.result(result)}</strong><span>{p.detail(result)}</span></> : err ? <span className="size-err" role="alert">{err}</span> : <span className="muted">{method === "b" && !wrap ? "" : c.checking}</span>}
        </div>}
        <footer>
          <button type="button" className="size-later" onClick={() => onLater(c.laterText)}>{c.later}</button>
          <button type="button" className="size-use" disabled={!result || (method === "a" && step === 1)} onClick={() => result && onUse(p.use(result))}>{c.use}</button>
        </footer>
        <p className="size-note">{c.laterNote}</p>
      </div>
    </div>
  );
}
