import { DragEvent, FormEvent, KeyboardEvent, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { aed, ApiError, customerApi, Json, range } from "../api";
import Icon from "../components/Icon";
import Logo from "../components/Logo";
import PhotoDrop, { validatePhoto } from "../components/PhotoDrop";
import SizeFinder from "../components/SizeFinder";
import { createTestRecording } from "../lib/testRecorder";

const KEY = "qirat.case";

const photoCache = new Map<string, string>();  // photo url -> blob url, so a photo already shown does not flash when the thread refreshes

/** The photo the customer sent, shown in their bubble the way WhatsApp shows an attached image. The file is private to the case, so it is
 *  fetched with the case token; the picture they just attached is shown straight from their own file. */
function ChatPhoto({ src, local, token, alt }: { src?: string | null; local?: string | null; token?: string; alt: string }) {
  const [url, setUrl] = useState<string | null>(local ?? (src ? photoCache.get(src) ?? null : null));
  const [full, setFull] = useState(false);
  useEffect(() => {
    if (local) { setUrl(local); return; }
    if (!src || !token) return;
    const hit = photoCache.get(src);
    if (hit) { setUrl(hit); return; }
    let alive = true;
    fetch(src, { headers: { "X-Case-Token": token } })
      .then((r) => (r.ok ? r.blob() : Promise.reject(new Error("photo"))))
      .then((b) => { const u = URL.createObjectURL(b); photoCache.set(src, u); if (alive) setUrl(u); })
      .catch(() => { /* the bubble keeps its text; nothing to show */ });
    return () => { alive = false; };
  }, [src, local, token]);
  if (!url) return <div className="wa-photo wa-photo-wait" aria-label={alt}><Icon name="image" /></div>;
  return (
    <>
      <button type="button" className="wa-photo" onClick={() => setFull(true)} aria-label={`Open ${alt}`}><img src={url} alt={alt} /></button>
      {full && <div className="wa-photo-full" role="dialog" aria-label={alt} onClick={() => setFull(false)}><img src={url} alt={alt} /></div>}
    </>
  );
}

const COPY = {
  en: {
    placeholder: "Message", send: "Send", note: "Your earlier request is no longer available here, so we started a new one.",
    title: "Design your piece", sub: "Describe it, or send a photo and tell us what to change. We price it at today's gold rate, and a jeweller checks every quote before you receive it.",
    consent: "I agree that the shop stores my photo to prepare this quote, and deletes it after the retention period.",
    consentNeeded: "Please tick the box to let the shop keep your photo.",
    waiting: "A jeweller is checking your quote. It will appear here as soon as it is approved.", contact: "The jeweller will contact you shortly.", online: "online", typing: "typing…", business: "Qirat Jewellers",
    privacy: "Photos are private and deleted after the retention period", checked: "Every quote is checked by a jeweller", live: "Priced at today's gold rate",
    encrypted: "Messages and calls are end-to-end encrypted. No one outside of this chat can read them.", today: "Today", home: "Back to home",
    drop: "Drop your photo to attach it", accept: "Accept this quote", accepted: "Quote accepted", unavailable: "No longer available", download: "Download PDF", again: "Start a new request",
    choose: "Choose this piece", inUse: "In use", exactPrice: "Exact price, VAT included", pricePending: "Price to be confirmed by the jeweller", gram: "g", to: "to", dir: "ltr", optCustom: "Made to your exact spec", optStock: "From our stock",
    quote: "Your quote", updated: "Updated quote", estimate: "Estimated total", total: "Total incl. VAT", aed: "AED", hint: "Enter to send · Shift+Enter for a new line",
    previewAlt: "Illustrative front, side and top views of the requested design",
    previewCaption: "Illustration only: not the final piece · front, side and top views",
    colours: { yellow: "yellow gold", white: "white gold", rose: "rose gold" } as Record<string, string>,
    examples: ["Like this photo, but with a smaller centre stone. Budget around AED 5,000", "An 18K rose gold solitaire ring with a 0.5 carat diamond", "A 22K yellow gold bangle, 20 cm"],
  },
  ar: {
    placeholder: "اكتب رسالة", send: "إرسال", note: "لم يعد طلبك السابق متاحاً هنا، لذلك بدأنا طلباً جديداً.",
    title: "صمّم قطعتك", sub: "صف القطعة أو أرسل صورة وأخبرنا بما تريد تغييره. نسعّرها بسعر الذهب اليوم ويراجع الصائغ كل عرض قبل أن يصلك.",
    consent: "أوافق على أن يحتفظ المحل بصورتي لإعداد هذا العرض وأن يحذفها بعد فترة الاحتفاظ.",
    consentNeeded: "يرجى تحديد المربع للسماح للمحل بالاحتفاظ بصورتك.",
    waiting: "الصائغ يراجع عرضك الآن، وسيظهر هنا فور اعتماده.", contact: "سيتواصل معك الصائغ قريباً.", online: "متصل", typing: "يكتب…", business: "قيراط للمجوهرات",
    privacy: "الصور خاصة وتُحذف بعد فترة الاحتفاظ", checked: "الصائغ يراجع كل عرض", live: "التسعير بسعر الذهب اليوم",
    encrypted: "الرسائل والمكالمات مشفّرة من طرف إلى طرف. لا يمكن لأحد خارج هذه المحادثة قراءتها.", today: "اليوم", home: "العودة إلى الرئيسية",
    drop: "أفلت الصورة لإرفاقها", accept: "قبول العرض", accepted: "تم قبول العرض", unavailable: "لم يعد متاحاً", download: "تنزيل PDF", again: "بدء طلب جديد",
    choose: "اختر هذه القطعة", inUse: "قيد الاستخدام", exactPrice: "السعر النهائي شاملاً الضريبة", pricePending: "يؤكد الصائغ السعر", gram: "غ", to: "إلى", dir: "rtl", optCustom: "مصنوعة حسب مواصفاتك", optStock: "من مخزوننا",
    quote: "عرض السعر", updated: "عرض محدّث", estimate: "الإجمالي التقديري", total: "الإجمالي شاملاً الضريبة", aed: "درهم", hint: "Enter للإرسال",
    previewAlt: "مناظر توضيحية للتصميم من الأمام والجانب والأعلى",
    previewCaption: "رسم توضيحي فقط وليس القطعة النهائية · من الأمام والجانب والأعلى",
    colours: { yellow: "ذهب أصفر", white: "ذهب أبيض", rose: "ذهب وردي" } as Record<string, string>,
    examples: ["مثل هذه الصورة لكن بحجر مركزي أصغر. ميزانيتي نحو ٥٠٠٠ درهم", "خاتم سوليتير ذهب وردي عيار ١٨ بألماسة ٠٫٥ قيراط", "إسورة ذهب أصفر عيار ٢٢ بطول ٢٠ سم"],
  },
};
type Copy = typeof COPY["en"];

function saved(): { id: string; token: string } | null {
  try { const v = localStorage.getItem(KEY); return v ? JSON.parse(v) : null; } catch { return null; }
}

function clock(ts: string): string {
  const d = new Date(ts.endsWith("Z") ? ts : `${ts}Z`);  // the server stores naive UTC
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function StockOptions({ options, t, enabled, onPick }: { options: Json[]; t: Copy; enabled: boolean; onPick: (name: string) => void }) {
  return (
    <div className="stock-grid wa-carousel" role="list" aria-label="Stock pieces">
      {options.map((o) => (
        <figure key={o.sku as string} className="stock-card" role="listitem">
          {o.image_url ? <img src={o.image_url as string} alt={o.name as string} loading="lazy" /> : <div className="stock-noimg" aria-hidden="true" />}
          <figcaption dir="auto">
            <strong>{o.name as string}</strong>
            {o.in_use ? <span className="badge ok">{t.inUse}</span> : null}
            {o.karat ? <span className="stock-spec">{o.karat as number}K {t.colours[o.colour as string] ?? (o.colour as string)} · {Number(o.weight_g).toFixed(2)} {t.gram}</span> : null}
            {(o.stones as string[] | undefined)?.length ? <span className="stock-stones">{(o.stones as string[]).join(", ")}</span> : null}
            {o.price ? (
              <>
                <span className="stock-price" dir={t.dir}><small>{t.aed}</small> {aed(o.price as string)}</span>
                <span className="muted small">{t.exactPrice}</span>
              </>
            ) : <span className="stock-price pending">{t.pricePending}</span>}
          </figcaption>
          <button type="button" className="wa-linkbtn" disabled={!enabled} onClick={() => onPick(o.name as string)}>{t.choose}</button>
        </figure>
      ))}
    </div>
  );
}

function QuoteCard({ m, t, canAccept, accepted, onAccept }: { m: Json; t: Copy; canAccept: boolean; accepted: boolean; onAccept: () => void }) {
  const q = m.quote as Json;
  const preview = q.preview as Json | undefined;
  // the other option of a custom + stock pair, or a quote a revised one has replaced: still shown, clearly not available any more
  const unavailable = q.status === "superseded";
  return (
    <div className={`quote-card${unavailable ? " unavailable" : ""}`}>
      {q.option && <div className="qc-option">{q.option_label ? `${q.option_label} · ${t.optCustom}` : q.option === "stock" ? `${t.optStock}: ${q.piece}` : t.optCustom}</div>}
      <div className="qc-head"><span>{m.kind === "reprice" ? t.updated : t.quote} · {q.ref}</span>{accepted && <span className="badge ok">{t.accepted}</span>}{unavailable && <span className="badge">{t.unavailable}</span>}</div>
      <div className="qc-total">
        <div className="qc-label">{q.kind === "exact" ? t.total : t.estimate}</div>
        <div className="qc-amount" dir={t.dir}><small>{t.aed}</small>{range(q.total_low as string, q.total_high as string, t.to)}</div>
      </div>
      <p className="qc-text" dir="auto">{m.body}</p>
      {preview?.status === "ok" && typeof preview.image_url === "string" && (
        <figure className="qc-preview">
          <img src={preview.image_url} alt={t.previewAlt} loading="lazy" />
          <figcaption>{t.previewCaption}</figcaption>
        </figure>
      )}
      {m.pdf_url && (
        <a className="wa-doc" href={m.pdf_url as string} target="_blank" rel="noreferrer">
          <span className="wa-doc-icon" aria-hidden="true"><Icon name="file" /></span>
          <span className="wa-doc-text"><strong>{q.ref}.pdf</strong><small>{t.download}</small></span>
          <Icon name="download" />
        </a>
      )}
      {canAccept && <div className="qc-actions"><button type="button" className="wa-linkbtn" onClick={onAccept}><Icon name="check" /> {t.accept}</button></div>}
    </div>
  );
}

export default function Chat() {
  const [session, setSession] = useState(saved());
  const [view, setView] = useState<Json | null>(null);
  const [text, setText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [consent, setConsent] = useState(false);
  const [lang, setLang] = useState<"en" | "ar">("en");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [finder, setFinder] = useState(false);
  const [outgoing, setOutgoing] = useState<Json | null>(null);  // the message just sent, shown at once while the reply is on its way
  const [over, setOver] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  const [savingRecording, setSavingRecording] = useState(false);
  const [recordingStatus, setRecordingStatus] = useState("");
  const [recordingError, setRecordingError] = useState("");
  const [recordingNote, setRecordingNote] = useState("");

  const uiLang: "en" | "ar" = view?.language === "ar" ? "ar" : view?.language === "en" ? "en" : lang;
  const t = COPY[uiLang];
  const messages = [...((view?.messages ?? []) as Json[]), ...(outgoing ? [outgoing] : [])];
  const sentCount = messages.filter((m) => m.quote && (m.quote as Json).status === "sent").length;  // two when a custom and a stock option were both sent
  const canPick = view?.waiting === "customer" && ((view?.pending_fields ?? []) as string[]).includes("stock_pick");
  const lastOptionsIdx = messages.reduce((acc, m, i) => (m.options ? i : acc), -1);
  const lastQuoteIdx = useMemo(() => { for (let i = messages.length - 1; i >= 0; i--) if (messages[i].quote) return i; return -1; }, [messages]);

  useEffect(() => {
    if (!session) return;
    let live = true;
    const load = () => customerApi.get(session.id, session.token).then((v) => live && setView(v)).catch((e) => {
      if (live && e instanceof ApiError && e.status === 404) forget();  // the saved case no longer exists on the server
    });
    void load();
    const timer = setInterval(load, 5000);  // pick up the quote once the jeweller approves
    return () => { live = false; clearInterval(timer); };
  }, [session]);

  useEffect(() => { end.current?.scrollIntoView?.({ behavior: "smooth", block: "end" }); }, [messages.length, busy]);

  function forget() {
    try { localStorage.removeItem(KEY); } catch { /* storage blocked */ }
    setSession(null);
    setView(null);
  }

  async function saveConversation() {
    if (!session) return;
    setSavingRecording(true);
    setRecordingStatus("");
    setRecordingError("");
    try {
      const recording = await createTestRecording(session.id, session.token, view, messages, recordingNote);
      const result = await customerApi.saveTestRecording(recording);
      setRecordingStatus(`Saved to ${result.saved_to}`);
      setRecordingError(recording.capture_errors.join("\n"));
    } catch (err) {
      setRecordingStatus(err instanceof Error ? err.message : "Could not save the conversation.");
    } finally {
      setSavingRecording(false);
    }
  }

  async function send(override?: string) {
    const body = (override ?? text).trim();
    if (!body && !file) return;
    if (file && !consent) { setError(t.consentNeeded); return; }
    const sent = { text: body, file, consent, typed: override === undefined };
    setBusy(true);
    setError("");
    setNotice("");
    // optimistic: the message appears in the thread and the box clears immediately; the server's copy replaces it on success
    setOutgoing({ direction: "in", kind: "message", body, has_image: !!file, photo_local: file ? URL.createObjectURL(file) : null, ts: new Date().toISOString().replace("Z", ""), sending: true });
    if (sent.typed) setText("");
    setFile(null);
    setConsent(false);
    const form = new FormData();
    form.set("text", body);
    if (file) { form.set("image", file); form.set("consent", String(consent)); }
    try {
      const begin = async () => {
        form.set("language", lang);
        const v = await customerApi.start(form);
        const s = { id: v.case_id as string, token: v.access_token as string };
        try { localStorage.setItem(KEY, JSON.stringify(s)); } catch { /* storage blocked */ }
        setSession(s);
        setView(v);
      };
      if (!session) {
        await begin();
      } else {
        try {
          setView(await customerApi.reply(session.id, session.token, form));
        } catch (err) {
          if (!(err instanceof ApiError && err.status === 404)) throw err;
          forget();  // the saved case is gone (for example the shop reset its data): start a fresh one with this message
          await begin();
          setNotice(t.note);
        }
      }
    } catch (err) {
      // nothing was sent: put back what they wrote (and the photo) so it is not lost
      if (sent.typed) setText(sent.text);
      setFile(sent.file);
      setConsent(sent.consent);
      setError(err instanceof ApiError ? err.message : "Could not send. Please try again.");
    }
    setOutgoing(null);
    setBusy(false);
  }

  const submit = (e: FormEvent) => { e.preventDefault(); void send(); };
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void send(); } };

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setOver(false);
    const f = e.dataTransfer?.files?.[0];
    if (!f) return;
    const problem = validatePhoto(f);
    if (problem) setError(problem); else { setError(""); setFile(f); }
  }

  async function accept(ref?: string) {
    if (!session) return;
    try { setView(await customerApi.accept(session.id, session.token, ref)); setError(""); }
    catch (err) { setError(err instanceof ApiError ? err.message : "Could not accept the quote."); }
  }

  // a piece shown as a card has its own "Choose this piece" button: repeating every name as a reply button only buries the cards
  const onCards = new Set(lastOptionsIdx < 0 ? [] : ((messages[lastOptionsIdx].options ?? []) as Json[]).map((o) => o.name as string));
  const quick = ((view?.quick_replies ?? []) as Json[])
    .filter((q) => view?.waiting === "customer" && !(canPick && q.field === "stock_pick" && onCards.has(q.label as string)));
  const finished = !!view?.finished;
  // a quote waiting for the customer's decision keeps the message box open: they can ask about it or ask for a change
  const closed = finished && view?.can_reply !== true;
  const acceptable = view?.acceptable_quotes as string[] | undefined;
  const hasContent = !!text.trim() || !!file;

  return (
    <div className={`wa-stage${import.meta.env.DEV ? " has-recorder" : ""}`} dir="ltr" lang={uiLang}>{/* the WhatsApp frame (header, profile, buttons) never mirrors; only message text changes direction */}
      <Link to="/" className="wa-home"><Icon name="back" /> Qirat demo</Link>
      <div className="wa-phone">
        <div className="wa-status" aria-hidden="true"><span>9:41</span><span className="wa-status-icons"><i className="sig" /><i className="wifi" /><i className="batt" /></span></div>
        <div
          className={`wa-screen dropzone${over ? " over" : ""}`}
          data-hint={t.drop}
          onDragOver={(e) => { e.preventDefault(); setOver(true); }}
          onDragLeave={(e) => { if (e.currentTarget === e.target) setOver(false); }}
          onDrop={onDrop}
        >
          <header className="wa-head">
            <Link to="/" className="wa-iconbtn" aria-label={t.home}><Icon name="back" /></Link>
            <span className="wa-avatar" aria-hidden="true"><Logo /></span>
            <div className="wa-title">
              <strong>{t.business} <span className="wa-verified" aria-hidden="true"><Icon name="check" /></span></strong>
              <span>{busy ? t.typing : t.online}</span>
            </div>
            {!session && (
              <div className="lang-toggle" role="group" aria-label="Language">
                <button type="button" aria-pressed={lang === "en"} onClick={() => setLang("en")}>EN</button>
                <button type="button" aria-pressed={lang === "ar"} onClick={() => setLang("ar")}>عربي</button>
              </div>
            )}
            {session && <span className="wa-head-icons" aria-hidden="true"><Icon name="video" /><Icon name="phone" /></span>}
            {session && <button type="button" className="wa-iconbtn" onClick={forget} disabled={busy} aria-label={t.again} title={t.again}><Icon name="plus" /></button>}
          </header>

          <div className="wa-log chat-log" aria-live="polite">
            <div className="wa-notice"><Icon name="lock" /> <span>{t.encrypted}</span></div>
            {messages.length === 0 ? (
              <div className="welcome wa-intro" dir={uiLang === "ar" ? "rtl" : "ltr"}>
                <span className="wa-intro-avatar" aria-hidden="true"><Logo /></span>
                <h1>{t.title}</h1>
                <p>{t.sub}</p>
                <div className="examples">
                  {t.examples.map((ex) => (
                    <button key={ex} type="button" className="example" onClick={() => setText(ex)}><Icon name="sparkle" /> <span>{ex}</span></button>
                  ))}
                </div>
                <div className="assure">
                  <span><Icon name="shield" /> {t.privacy}</span><span><Icon name="check" /> {t.checked}</span><span><Icon name="coin" /> {t.live}</span>
                </div>
              </div>
            ) : <div className="wa-day"><span>{t.today}</span></div>}
            {messages.map((m, i) => {
              const mine = m.direction === "in";
              return (
                <div key={i} className={`msg ${m.direction}${m.sending ? " sending" : ""}${m.quote ? " has-card" : ""}`} aria-busy={m.sending ? true : undefined}>
                  <div className="bubble" dir="auto">
                    {m.quote ? (
                      <QuoteCard m={m} t={t}
                        canAccept={acceptable ? acceptable.includes((m.quote as Json).ref as string)
                          : (m.quote as Json).status === "sent" && view?.quote_status === "sent" && (sentCount > 1 || i === lastQuoteIdx)}
                        accepted={(m.quote as Json).status === "accepted" || (view?.quote_status === "accepted" && i === lastQuoteIdx && !(m.quote as Json).option)} onAccept={() => void accept(acceptable || sentCount > 1 ? ((m.quote as Json).ref as string) : undefined)} />
                    ) : (
                      <>
                        {m.has_image && <ChatPhoto src={m.photo_url as string | undefined} local={m.photo_local as string | undefined} token={session?.token} alt="Your photo" />}
                        {m.body && <span className="wa-text">{m.body}</span>}
                        {m.options && <StockOptions options={m.options as Json[]} t={t} enabled={canPick && i === lastOptionsIdx && !busy} onPick={(name) => void send(name)} />}
                      </>
                    )}
                    <span className="wa-meta">
                      <time>{m.sending ? "" : clock(m.ts)}</time>
                      {mine && <Icon name={m.sending ? "check" : "ticks"} className={`wa-ticks${m.sending ? "" : " read"}`} />}
                    </span>
                  </div>
                </div>
              );
            })}
            {view?.waiting === "jeweller" && !finished && <p className="wa-system"><Icon name="clock" /> {view?.needs_person ? t.contact : t.waiting}</p>}
            {busy && <div className="msg out"><div className="bubble typing" aria-label="Typing"><span /><span /><span /></div></div>}
            <div ref={end} />
          </div>

          {closed ? (
            <div className="wa-composer"><button type="button" className="wa-pillbtn" onClick={forget}>{t.again}</button></div>
          ) : (
            <>
              {quick.length > 0 && (
                <div className="chips wa-chips" role="group" aria-label="Quick replies">
                  {quick.map((q, i) => (
                    <button key={`${q.field}-${i}`} type="button" disabled={busy} className={`chip-btn${q.value === "yes" || q.value === "نعم" ? " primary" : ""}`} onClick={() => (q.value === "__size_help__" ? setFinder(true) : void send(q.value as string))}>{q.label}</button>
                  ))}
                </div>
              )}
              <form className="wa-composer" onSubmit={submit}>
                {file && <PhotoDrop file={file} onChange={setFile} onError={setError} disabled={busy} />}
                {file && (
                  <label className="consent">
                    <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
                    <span>{t.consent}</span>
                  </label>
                )}
                {notice && <p role="status" className="wa-note">{notice}</p>}
                {error && <p role="alert" className="wa-error">{error}</p>}
                <div className="wa-row">
                  <div className="wa-pill">
                    <span className="wa-emoji" aria-hidden="true"><Icon name="smile" /></span>
                    <textarea
                      value={text} onChange={(e) => setText(e.target.value)} onKeyDown={onKey} rows={1} dir="auto" aria-label="Your message" placeholder={t.placeholder}
                      onPaste={(e) => {
                        const f = Array.from(e.clipboardData?.files ?? []).find((x) => x.type.startsWith("image/"));
                        if (!f) return;
                        e.preventDefault();
                        const problem = validatePhoto(f);
                        if (problem) setError(problem); else { setError(""); setFile(f); }
                      }}
                    />
                    {!file && <PhotoDrop file={file} onChange={setFile} onError={setError} disabled={busy} />}
                    <span className="wa-emoji wa-cam" aria-hidden="true"><Icon name="camera" /></span>
                  </div>
                  <button type="submit" className="wa-send" aria-label={t.send} disabled={busy || !hasContent || (!!file && !consent)}><Icon name={hasContent ? "send" : "mic"} /></button>
                </div>
              </form>
            </>
          )}
          {finder && (
            <SizeFinder piece={view?.piece_type === "bangle" ? "bangle" : "ring"} lang={uiLang} onClose={() => setFinder(false)}
              onUse={(msg) => { setFinder(false); void send(msg); }} onLater={(msg) => { setFinder(false); void send(msg); }} />
          )}
        </div>
      </div>
      {import.meta.env.DEV && (
        <aside className="wa-recorder" aria-label="Temporary test conversation recorder">
          <strong>Record a conversation issue</strong>
          <p>Development only. Add what went wrong; the chat and its context are saved with your note, so a screenshot is not needed.</p>
          <label className="field wa-recorder-note">Issue note (optional)
            <textarea value={recordingNote} onChange={(e) => setRecordingNote(e.target.value)} maxLength={4000}
              rows={4} placeholder="What did the customer ask, and what should the assistant have done?" />
          </label>
          <button type="button" className="btn sm" disabled={!session || busy || savingRecording || messages.length === 0}
            onClick={() => void saveConversation()}>
            {savingRecording ? "Saving…" : "Save conversation"}
          </button>
          {recordingStatus && <p className="wa-recorder-status" role="status">{recordingStatus}</p>}
          {recordingError && <p className="wa-recorder-error" role="alert">Image capture issue: {recordingError}</p>}
        </aside>
      )}
    </div>
  );
}
