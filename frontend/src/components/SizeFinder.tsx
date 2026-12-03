import { useEffect, useRef, useState } from "react";
import { ApiError, Json, customerApi } from "../api";
import Icon from "./Icon";

type Piece = "ring" | "bangle";

const COPY = {
  en: {
    ring: {
      title: "Find your ring size", a: "Measure a ring I own", b: "Measure my finger",
      aHelp: "Measure straight across the inside of a ring you already wear, from inside edge to inside edge. Do not measure the outside. Enter millimetres.",
      bHelp: "Wrap a strip of paper or a thread around the base of your finger, mark where it overlaps, lay it flat and measure the length in millimetres.",
      aLabel: "Inside diameter of my ring (mm)", bLabel: "Length around my finger (mm)",
      result: (r: Json) => `Ring size US ${r.us} · EU ${r.eu}`,
      detail: (r: Json) => `Inside diameter ${r.diameter_mm} mm · circumference ${r.circumference_mm} mm`,
      use: (r: Json) => `My ring size is US ${r.us} (EU ${r.eu})`,
    },
    bangle: {
      title: "Find your bangle size", a: "Measure a bangle I own", b: "Measure my hand",
      aHelp: "Measure straight across the inside of a bangle you already wear, from inside edge to inside edge. Do not measure the outside. Enter millimetres.",
      bHelp: "Bring your thumb and little finger together and wrap a strip of paper or thread round the widest part of your hand. Mark where it overlaps and measure the length in millimetres.",
      aLabel: "Inside diameter of my bangle (mm)", bLabel: "Length around my hand (mm)",
      result: (r: Json) => `Bangle size ${r.size_in}`,
      detail: (r: Json) => `Standard inside diameter ${r.size_mm} mm (${r.size_in} inches)`,
      use: (r: Json) => `My bangle size is ${r.size_in}`,
    },
    ringDiameterError: "Enter an inside diameter from 12 to 24 mm. If 55 mm is the length around your finger, choose “Measure my finger”.",
    ringCircumferenceError: "Enter a finger circumference from 38 to 76 mm.",
    bangleDiameterError: "Enter an inside diameter from 45 to 90 mm.",
    bangleCircumferenceError: "Enter a hand circumference from 140 to 280 mm.",
    use: "Use this size", later: "I'll decide later", close: "Close", checking: "Calculating…",
    laterText: "I don't know my size, I will decide later", laterNote: "No problem. The jeweller will confirm your size before the piece is made.",
  },
  ar: {
    ring: {
      title: "اعرف مقاس خاتمك", a: "قياس خاتم لدي", b: "قياس إصبعي",
      aHelp: "قِس القطر الداخلي لخاتم ترتديه من الحافة الداخلية إلى الحافة الداخلية المقابلة، ولا تقس القطر الخارجي. أدخل القياس بالمليمتر.",
      bHelp: "لفّ شريطاً من الورق أو خيطاً حول أسفل الإصبع، وعلّم موضع التقاء الطرفين، ثم افرده وقس طوله بالمليمتر.",
      aLabel: "القطر الداخلي لخاتمي (مم)", bLabel: "الطول حول إصبعي (مم)",
      result: (r: Json) => `مقاس الخاتم US ${r.us} · EU ${r.eu}`,
      detail: (r: Json) => `القطر الداخلي ${r.diameter_mm} مم · المحيط ${r.circumference_mm} مم`,
      use: (r: Json) => `مقاس خاتمي US ${r.us} (EU ${r.eu})`,
    },
    bangle: {
      title: "اعرف مقاس إسورتك", a: "قياس إسورة لدي", b: "قياس يدي",
      aHelp: "قِس القطر الداخلي لإسورة ترتديها من الحافة الداخلية إلى الحافة الداخلية المقابلة، ولا تقس القطر الخارجي. أدخل القياس بالمليمتر.",
      bHelp: "قرّب الإبهام من الخنصر ولفّ شريطاً من الورق أو خيطاً حول أعرض جزء في يدك، وعلّم موضع التقاء الطرفين وقس طوله بالمليمتر.",
      aLabel: "القطر الداخلي لإسورتي (مم)", bLabel: "الطول حول يدي (مم)",
      result: (r: Json) => `مقاس الإسورة ${r.size_in}`,
      detail: (r: Json) => `القطر الداخلي القياسي ${r.size_mm} مم (${r.size_in} إنش)`,
      use: (r: Json) => `مقاس إسورتي ${r.size_in}`,
    },
    ringDiameterError: "أدخل قطراً داخلياً من 12 إلى 24 مم. إذا كان 55 مم هو طول ما حول الإصبع، فاختر «قياس إصبعي».",
    ringCircumferenceError: "أدخل محيط إصبع من 38 إلى 76 مم.",
    bangleDiameterError: "أدخل قطراً داخلياً من 45 إلى 90 مم.",
    bangleCircumferenceError: "أدخل محيط يد من 140 إلى 280 مم.",
    use: "استخدم هذا المقاس", later: "سأحدده لاحقاً", close: "إغلاق", checking: "جارٍ الحساب…",
    laterText: "لا أعرف مقاسي، سأحدده لاحقاً", laterNote: "لا مشكلة. سيؤكد الصائغ مقاسك قبل تصنيع القطعة.",
  },
} as const;

const RANGE: Record<Piece, { diameter: { min: number; max: number }; circumference: { min: number; max: number } }> = {
  ring: { diameter: { min: 12, max: 24 }, circumference: { min: 38, max: 76 } },
  bangle: { diameter: { min: 45, max: 90 }, circumference: { min: 140, max: 280 } },
};

/** A bottom sheet that converts a measured ring or bangle dimension to a standard size. */
export default function SizeFinder({ piece, lang, onUse, onLater, onClose }:
  { piece: Piece; lang: "en" | "ar"; onUse: (text: string) => void; onLater: (text: string) => void; onClose: () => void }) {
  const c = COPY[lang];
  const p = c[piece];
  const [method, setMethod] = useState<"a" | "b">("a");
  const [measurement, setMeasurement] = useState("");
  const [result, setResult] = useState<Json | null>(null);
  const [err, setErr] = useState("");
  const sheet = useRef<HTMLDivElement>(null);
  useEffect(() => { if (sheet.current) sheet.current.scrollTop = 0; }, [method]);

  useEffect(() => {
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onClose]);

  // the size is always computed by the server (one set of tables for the chat, the API and typed millimetres)
  useEffect(() => {
    let live = true;
    if (!measurement.trim()) {
      setResult(null);
      setErr("");
      return () => { live = false; };
    }
    const value = Number(measurement);
    const dimension = method === "a" ? "diameter" : "circumference";
    const limits = RANGE[piece][dimension];
    if (!Number.isFinite(value) || value < limits.min || value > limits.max) {
      setResult(null);
      setErr(piece === "ring"
        ? (method === "a" ? c.ringDiameterError : c.ringCircumferenceError)
        : (method === "a" ? c.bangleDiameterError : c.bangleCircumferenceError));
      return () => { live = false; };
    }
    const q = method === "a"
      ? { diameter_mm: value }
      : { [piece === "ring" ? "circumference_mm" : "hand_circumference_mm"]: value };
    const timer = setTimeout(() => {
      customerApi.sizing(piece, q)
        .then((r) => { if (live) { setResult(r); setErr(""); } })
        .catch((e) => { if (live) { setResult(null); setErr(e instanceof ApiError ? e.message : "Could not work out the size."); } });
    }, 200);
    return () => { live = false; clearTimeout(timer); };
  }, [method, measurement, piece, c]);

  const limits = RANGE[piece][method === "a" ? "diameter" : "circumference"];
  return (
    <div className="size-back" role="presentation" onClick={onClose}>
      <div ref={sheet} className="size-sheet" role="dialog" aria-modal="true" aria-label={p.title} dir={lang === "ar" ? "rtl" : "ltr"} lang={lang} onClick={(e) => e.stopPropagation()}>
        <header>
          <h2>{p.title}</h2>
          <button type="button" className="wa-iconbtn" aria-label={c.close} onClick={onClose}><Icon name="x" /></button>
        </header>
        <div className="size-tabs" role="tablist">
          <button type="button" role="tab" aria-selected={method === "a"} className={method === "a" ? "on" : ""} onClick={() => { setMethod("a"); setMeasurement(""); setResult(null); setErr(""); }}>{p.a}</button>
          <button type="button" role="tab" aria-selected={method === "b"} className={method === "b" ? "on" : ""} onClick={() => { setMethod("b"); setMeasurement(""); setResult(null); setErr(""); }}>{p.b}</button>
        </div>

        {method === "a" ? (
          <div className="size-body">
            <p className="size-help">{p.aHelp}</p>
            <label className="field size-field">{p.aLabel}
              <input type="number" inputMode="decimal" min={limits.min} max={limits.max} step="0.1" value={measurement}
                onChange={(e) => setMeasurement(e.target.value)} placeholder={piece === "ring" ? "17.5" : "61"} />
            </label>
          </div>
        ) : (
          <div className="size-body">
            <p className="size-help">{p.bHelp}</p>
            <label className="field size-field">{p.bLabel}
              <input type="number" inputMode="decimal" min={limits.min} max={limits.max} step="0.1" value={measurement}
                onChange={(e) => setMeasurement(e.target.value)} placeholder={piece === "ring" ? "55" : "190"} />
            </label>
          </div>
        )}

        {measurement && <div className="size-result" aria-live="polite">
          {result ? <><strong>{p.result(result)}</strong><span>{p.detail(result)}</span></> : err ? <span className="size-err" role="alert">{err}</span> : <span className="muted">{c.checking}</span>}
        </div>}
        <footer>
          <button type="button" className="size-later" onClick={() => onLater(c.laterText)}>{c.later}</button>
          <button type="button" className="size-use" disabled={!result} onClick={() => result && onUse(p.use(result))}>{c.use}</button>
        </footer>
        <p className="size-note">{c.laterNote}</p>
      </div>
    </div>
  );
}
