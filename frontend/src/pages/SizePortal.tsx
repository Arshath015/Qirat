import { useState } from "react";
import { Link } from "react-router-dom";
import Icon from "../components/Icon";
import SizeFinder from "../components/SizeFinder";

type Piece = "ring" | "bangle";
type Language = "en" | "ar";

const COPY = {
  en: {
    home: "Back to Qirat",
    eyebrow: "A private fit guide",
    title: "Find your size, with confidence",
    intro: "Measure the inside of a ring or bangle you own, or measure around your finger or hand with paper or thread. No camera or bank card is needed.",
    ring: "Find my ring size",
    ringText: "Measure its inside diameter or measure around your finger.",
    bangle: "Find my bangle size",
    bangleText: "Measure its inside diameter or measure around your hand.",
    reset: "Measure another piece",
    note: "This guided measurement is an estimate, not a guarantee of fit. A jeweller should confirm the size before your piece is made.",
    privacy: "No camera or photos are used. Your measurement is only used to calculate a size; it is not attached to a chat unless you choose Use this size.",
    later: "No problem. You can decide your size later; a jeweller should confirm it before the piece is made.",
  },
  ar: {
    home: "العودة إلى قيراط",
    eyebrow: "دليل مقاسك الخاص",
    title: "اعرف مقاسك بثقة",
    intro: "قِس القطر الداخلي لخاتم أو إسورة لديك، أو قِس حول إصبعك أو يدك بورق أو خيط. لا حاجة إلى كاميرا أو بطاقة مصرفية.",
    ring: "اعرف مقاس الخاتم",
    ringText: "قِس القطر الداخلي للخاتم أو محيط إصبعك.",
    bangle: "اعرف مقاس الإسورة",
    bangleText: "قِس القطر الداخلي للإسورة أو محيط يدك.",
    reset: "قياس قطعة أخرى",
    note: "هذا القياس الإرشادي تقديري ولا يضمن الملاءمة. ينبغي للصائغ تأكيد المقاس قبل صنع القطعة.",
    privacy: "لا تُستخدم كاميرا أو صور. يُستخدم القياس لحساب المقاس فقط، ولا يُرفق بالمحادثة إلا إذا اخترت استخدام هذا المقاس.",
    later: "لا مشكلة. يمكنك تحديد مقاسك لاحقاً، وينبغي للصائغ تأكيده قبل صنع القطعة.",
  },
} as const;

export default function SizePortal() {
  const [language, setLanguage] = useState<Language>("en");
  const [piece, setPiece] = useState<Piece | null>(null);
  const [result, setResult] = useState("");
  const copy = COPY[language];

  function finish(message: string) {
    setResult(message);
    setPiece(null);
  }

  return (
    <main className="size-portal" lang={language} dir={language === "ar" ? "rtl" : "ltr"}>
      <div className="size-portal-shell">
        <header className="size-portal-head">
          <Link to="/" className="size-portal-home"><Icon name="back" /> {copy.home}</Link>
          <div className="lang-toggle" role="group" aria-label="Language">
            <button type="button" aria-pressed={language === "en"} onClick={() => setLanguage("en")}>EN</button>
            <button type="button" aria-pressed={language === "ar"} onClick={() => setLanguage("ar")}>عربي</button>
          </div>
        </header>

        <section className="size-portal-hero" aria-labelledby="size-portal-title">
          <span className="size-portal-eyebrow">{copy.eyebrow}</span>
          <h1 id="size-portal-title">{copy.title}</h1>
          <p>{copy.intro}</p>
        </section>

        <section className="size-portal-options" aria-label={copy.eyebrow}>
          <button type="button" className="size-portal-option" onClick={() => { setResult(""); setPiece("ring"); }}>
            <span className="size-portal-mark" aria-hidden="true"><Icon name="sparkle" /></span>
            <strong>{copy.ring}</strong>
            <span>{copy.ringText}</span>
            <span className="size-portal-cta">{copy.ring} <Icon name="arrow" /></span>
          </button>
          <button type="button" className="size-portal-option" onClick={() => { setResult(""); setPiece("bangle"); }}>
            <span className="size-portal-mark" aria-hidden="true"><Icon name="sparkle" /></span>
            <strong>{copy.bangle}</strong>
            <span>{copy.bangleText}</span>
            <span className="size-portal-cta">{copy.bangle} <Icon name="arrow" /></span>
          </button>
        </section>

        {result && (
          <section className="size-portal-result" role="status" aria-live="polite">
            <span className="size-portal-eyebrow">{copy.eyebrow}</span>
            <strong>{result}</strong>
            <button type="button" className="btn sm" onClick={() => setResult("")}>{copy.reset}</button>
          </section>
        )}

        <footer className="size-portal-foot">
          <p>{copy.note}</p>
          <p>{copy.privacy}</p>
        </footer>
      </div>

      {piece && (
        <SizeFinder
          piece={piece}
          lang={language}
          onClose={() => setPiece(null)}
          onUse={(message) => finish(message)}
          onLater={() => finish(copy.later)}
        />
      )}
    </main>
  );
}
