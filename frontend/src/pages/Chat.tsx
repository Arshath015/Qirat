import { FormEvent, useEffect, useRef, useState } from "react";
import { ApiError, customerApi, Json } from "../api";
import PhotoDrop, { validatePhoto } from "../components/PhotoDrop";

const KEY = "qirat.case";

const KEY_NOTE = "Your earlier request is no longer available here, so we started a new one.";

function saved(): { id: string; token: string } | null {
  try { const v = localStorage.getItem(KEY); return v ? JSON.parse(v) : null; } catch { return null; }
}

export default function Chat() {
  const [session, setSession] = useState(saved());
  const [view, setView] = useState<Json | null>(null);
  const [text, setText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [consent, setConsent] = useState(false);
  const [lang, setLang] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [fileKey, setFileKey] = useState(0);
  const [notice, setNotice] = useState("");
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!session) return;
    let live = true;
    const load = () => customerApi.get(session.id, session.token).then((v) => live && setView(v)).catch((e) => {
      if (live && e instanceof ApiError && e.status === 404) forget();  // the saved case no longer exists on the server
    });
    void load();
    const t = setInterval(load, 5000); // pick up the quote once the jeweller approves
    return () => { live = false; clearInterval(t); };
  }, [session]);

  useEffect(() => { end.current?.scrollIntoView?.({ behavior: "smooth" }); }, [view?.messages?.length]);

  function forget() {
    try { localStorage.removeItem(KEY); } catch { /* storage blocked */ }
    setSession(null);
    setView(null);
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!text.trim() && !file) return;
    setBusy(true);
    setError("");
    setNotice("");
    const form = new FormData();
    form.set("text", text);
    if (!session && lang) form.set("language", lang);
    if (file) { form.set("image", file); form.set("consent", String(consent)); }
    try {
      const begin = async () => {
        if (lang) form.set("language", lang);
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
          setNotice(KEY_NOTE);
        }
      }
      setText("");
      setFile(null);
      setFileKey((k) => k + 1);
      setConsent(false);
    } catch (err) { setError(err instanceof ApiError ? err.message : "Could not send."); }
    setBusy(false);
  }

  async function accept() {
    if (!session) return;
    try { setView(await customerApi.accept(session.id, session.token)); setError(""); }
    catch (err) { setError(err instanceof ApiError ? err.message : "Could not accept the quote."); }
  }

  function newRequest() {
    try { localStorage.removeItem(KEY); } catch { /* storage blocked */ }
    setSession(null); setView(null);
  }

  const messages = (view?.messages ?? []) as Json[];
  const rtl = view?.language === "ar";

  return (
    <div className="chat" dir={rtl ? "rtl" : "ltr"}>
      <h1>Custom jewellery order</h1>
      {messages.length === 0 && <p className="muted">Describe the piece you want, or send a photo. English or Arabic. أرسل وصفاً أو صورة.</p>}
      <div className="log" aria-live="polite">
        {messages.map((m, i) => (
          <div key={i} className={`bubble ${m.direction}`}>
            {m.body}
            {m.pdf_url && <div><a href={m.pdf_url} target="_blank" rel="noreferrer">Download quote (PDF)</a></div>}
          </div>
        ))}
        {view?.quote_status === "sent" && (
          <p><button type="button" className="primary" onClick={accept}>Accept this quote</button></p>
        )}
        {error && <p role="alert" className="error">{error}</p>}
        {view?.waiting === "jeweller" && <p className="muted">Waiting for our jeweller to check your quote…</p>}
        <div ref={end} />
      </div>
      {view?.quote_status === "accepted" && <p role="status">Thank you, your quote is accepted. Our jeweller will be in touch.</p>}
      {view?.finished ? (
        <p><button type="button" onClick={newRequest}>Start a new request</button></p>
      ) : (
        <form className="composer" onSubmit={submit}>
          <textarea value={text} onChange={(e) => setText(e.target.value)} rows={2} aria-label="Your message"
            onPaste={(e) => {
              const f = Array.from(e.clipboardData?.files ?? []).find((x) => x.type.startsWith("image/"));
              if (!f) return;
              e.preventDefault();
              const problem = validatePhoto(f);
              if (problem) setError(problem); else { setError(""); setFile(f); }
            }}
            placeholder="e.g. Like this, in 18K rose gold, under AED 6,000" />
          {!session && (
            <label className="check">Language / اللغة
              <select value={lang} onChange={(e) => setLang(e.target.value)}>
                <option value="">Auto-detect</option><option value="en">English</option><option value="ar">العربية</option>
              </select>
            </label>
          )}
          <PhotoDrop key={fileKey} file={file} onChange={setFile} onError={setError} />
          {file && (
            <label className="check">
              <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
              I agree that the shop stores my photo to prepare this quote, and deletes it after the retention period.
            </label>
          )}
          {notice && <p role="status" className="muted">{notice}</p>}
          {error && <p role="alert" className="error">{error}</p>}
          <button type="submit" className="primary" disabled={busy || (!!file && !consent)}>Send</button>
        </form>
      )}
    </div>
  );
}
