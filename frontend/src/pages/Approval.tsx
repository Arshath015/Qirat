import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, aed, Json, jewellerApi, range } from "../api";
import ApprovalSection from "../components/ApprovalSection";
import BundlePanel from "../components/BundlePanel";
import FitCard from "../components/FitCard";
import PhotoAnalysis from "../components/PhotoAnalysis";
import Icon from "../components/Icon";
import { useToast } from "../components/Toast";

const CUSTOM = "__custom__";
const KARATS = [24, 22, 21, 18, 14, 9];
const COLOURS = ["yellow", "white", "rose"];

const ACK_TEXT: Record<string, string> = {
  "unconfirmed:karat": "The karat is unconfirmed: the customer hedged it (\"probably\") and never confirmed it.",
  "low_confidence:karat": "The karat is low confidence: it was never clearly stated or confirmed.",
  "unconfirmed:size": "The size is unconfirmed: the customer hedged it and never confirmed it.",
  size_unconfirmed: "The customer does not know their ring or bangle size yet. The estimate assumes a medium size: confirm the size with them before the piece is made.",
  "unconfirmed:stones": "The stone details are unconfirmed: the customer hedged them and never confirmed them.",
  "unconfirmed:piece_type": "The piece type is unconfirmed.",
};

const STATUS: Record<string, { label: string; tone: string }> = {
  pending_approval: { label: "Awaiting approval", tone: "warn" }, approved: { label: "Approved", tone: "ok" }, sent: { label: "Sent to customer", tone: "ok" },
  rejected: { label: "Rejected", tone: "bad" }, customer_declined: { label: "Customer declined", tone: "bad" },
  superseded: { label: "Superseded", tone: "" }, accepted: { label: "Accepted by customer", tone: "ok" }, draft: { label: "Draft", tone: "" },
};

function Confidence({ value }: { value: number }) {
  const pct = Math.round(value * 100);
  const tone = value >= 0.75 ? "ok" : value >= 0.6 ? "warn" : "bad";
  return (
    <span className={`conf ${tone}`} title={`confidence ${pct}%`}>
      <span className="bar"><span style={{ width: `${pct}%` }} /></span>
      {pct}%
    </span>
  );
}

const flagTone = (f: string) => (f.startsWith("over_budget") || f.startsWith("unsupported") || f.startsWith("implausible") ? "bad" : "warn");

export default function Approval() {
  const { quoteId = "" } = useParams();
  const [d, setD] = useState<Json | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [rejectReason, setRejectReason] = useState("");
  const [followupInstruction, setFollowupInstruction] = useState("");
  const [followupError, setFollowupError] = useState("");
  const [followupStatus, setFollowupStatus] = useState("");
  const [acked, setAcked] = useState<string[]>([]);
  const [compareSku, setCompareSku] = useState<string | null>(null);
  const [photoUrl, setPhotoUrl] = useState("");
  const [photoNote, setPhotoNote] = useState("");
  const [open, setOpen] = useState<Record<string, boolean>>({ request: false, spec: true, photo: true, quote: true, stock: false, edit: false, versions: false });
  const [edit, setEdit] = useState<Json>({ sku: "", weight: "", making: "", karat: "", colour: "", ringSize: "" });
  const toast = useToast();
  // The quote this page is showing. A response for any other quote (a slow load of the one visited before, or an answer about a
  // different quote) must never replace it: that looked like the page navigating to another quote on its own.
  const viewing = useRef("");

  const load = useCallback(async (id: string) => {
    try {
      const q = await jewellerApi.quote(id);
      if (viewing.current !== id) return;
      setD(q);
      setEdit({ sku: q.chosen_sku ?? CUSTOM, weight: q.confirmed_weight_g ?? "", making: q.making_override_aed ?? "", karat: "", colour: "", ringSize: "" });
      setError("");
    } catch (e) { if (viewing.current === id) setError(e instanceof ApiError ? e.message : "Could not load the quote."); }
  }, []);

  useEffect(() => { viewing.current = quoteId; void load(quoteId); }, [quoteId, load]);
  useEffect(() => {
    if (!d?.awaiting_customer_followup) return;
    const timer = window.setInterval(() => { void load(quoteId); }, 5000);
    return () => window.clearInterval(timer);
  }, [d?.awaiting_customer_followup, load, quoteId]);

  const photoPath = d?.spec?.reference_images?.[0] as string | undefined;
  useEffect(() => {
    setPhotoUrl(""); setPhotoNote("");
    if (!photoPath) return;
    let url = "";
    jewellerApi.photo(photoPath).then((u) => { url = u; setPhotoUrl(u); })
      .catch((e) => setPhotoNote(e instanceof ApiError ? e.message : "Could not load the photo."));
    return () => { if (url) URL.revokeObjectURL(url); };
  }, [photoPath]);

  if (error && !d) return <p role="alert" className="error">{error}</p>;
  if (!d) return <p className="muted">Loading…</p>;

  const pending = d.status === "pending_approval";
  const awaitingCustomerFollowup = !!d.awaiting_customer_followup;
  const followupThreads = (d.followup_threads ?? []) as Json[];
  const matches = (d.matches ?? []) as Json[];
  const compare = matches.find((m) => m.sku === compareSku) ?? matches.find((m) => m.sku === d.chosen_sku) ?? matches[0];
  const ackRequired = ((d.ack_required ?? []) as string[]);
  const allAcked = ackRequired.every((f) => acked.includes(f));
  const quote = d.quote as Json;
  const st = awaitingCustomerFollowup
    ? { label: "Waiting for customer", tone: "warn" }
    : STATUS[d.status] ?? { label: d.status, tone: "" };
  const flags = d.flags as string[];
  const photoStatus = d.photo?.vision_check as "confirmed" | "review" | "unavailable" | undefined;
  const photoVerified = photoStatus === "confirmed" || photoStatus === "review";
  const photoNotes = (d.photo?.notes as string[] | undefined) ?? [];
  const photoWarnings = (d.photo?.warnings as string[] | undefined) ?? [];

  const hasPhoto = !!photoPath || !!d.photo;
  const steps = [
    { id: "request", label: "Request" }, { id: "spec", label: "Spec" }, ...(hasPhoto ? [{ id: "photo", label: "Reference image" }] : []),
    { id: "quote", label: "Quote and fit" }, { id: "stock", label: "Stock" }, ...(pending && !d.bundle && !awaitingCustomerFollowup ? [{ id: "edit", label: "Re-price" }] : []), { id: "versions", label: "Versions" },
  ].map((x, i) => ({ ...x, n: i + 1 }));
  const n = (id: string) => steps.find((x) => x.id === id)?.n ?? 0;
  const flaggedRows = ((d.spec_rows ?? []) as Json[]).filter((r) => r.flagged).length;
  const toggle = (id: string) => setOpen((cur) => ({ ...cur, [id]: !cur[id] }));
  const jump = (id: string) => {
    setOpen((cur) => ({ ...cur, [id]: true }));
    setTimeout(() => document.getElementById(`sec-${id}`)?.scrollIntoView({ behavior: "smooth", block: "start" }), 30);
  };

  /** Run a jeweller action. The page stays on the same quote and shows its new state (for example "sent" after approving);
   *  only an edit, which creates a new version on purpose, moves to the quote it returns (``switches``). */
  async function act(fn: () => Promise<Json>, done: (r: Json) => string, switches = false) {
    setBusy(true);
    try {
      const r = await fn();
      if (switches) { viewing.current = r.quote_id as string; setD(r); }
      else if (r.quote_id === viewing.current) setD(r);
      else await load(viewing.current);  // the answer was about another quote: show this one's real state instead
      setError("");
      toast(done(r));
    } catch (e) { setError(e instanceof ApiError ? e.message : "Action failed."); }
    setBusy(false);
  }

  function checkPhotoAgain() {
    void act(
      () => jewellerApi.checkPhoto(d!.quote_id as string),
      (r) => (r.photo as Json)?.vision_check === "confirmed"
        ? "Photo findings passed the vision cross-check."
        : (r.photo as Json)?.vision_check === "review"
          ? "Some photo findings need manual review; confirmed results remain shown."
          : "The vision check is unavailable."
    );
  }

  function decideBundle(approve: string[], acknowledged: string[], rejectReason?: string) {
    const b = d!.bundle as Json;
    void act(() => jewellerApi.decideBundle(b.id as string, { approve, acknowledged, reject_reason: rejectReason, quote_id: d!.quote_id as string }),
      () => approve.length === 2 ? "Both options approved and sent to the customer" : approve.length === 1 ? `The ${approve[0]} option was approved and sent` : "Neither option was offered");
  }

  function applyEdits() {
    const body: Json = { sku: edit.sku || undefined };
    if (edit.weight !== "") body.confirmed_weight_g = edit.weight; else if (d!.confirmed_weight_g) body.clear_confirmed_weight = true;
    if (edit.making !== "") body.making_override_aed = edit.making; else if (d!.making_override_aed) body.clear_making_override = true;
    if (edit.karat) body.karat = Number(edit.karat);
    if (edit.colour) body.colour = edit.colour;
    if (edit.ringSize !== "") body.ring_size = edit.ringSize;
    void act(async () => { const r = await jewellerApi.edit(d!.quote_id, body); window.history.replaceState(null, "", `/jeweller/quotes/${r.quote_id}`); return r; },
      (r) => `Re-priced as ${r.quote_id} (version ${r.version})`, true);
  }

  async function sendFollowup() {
    const instruction = followupInstruction.trim();
    if (!instruction) return;
    setBusy(true);
    setFollowupError("");
    setFollowupStatus("");
    try {
      const r = await jewellerApi.followup(d!.quote_id, instruction);
      setD(r);
      setFollowupInstruction("");
      setError("");
      setFollowupStatus("Follow-up sent to the customer chat. Replies will appear here.");
      toast("The agent sent a follow-up. Approval is paused until the customer replies.");
    } catch (e) {
      setFollowupError(e instanceof ApiError ? e.message : "The follow-up could not be sent.");
    } finally {
      setBusy(false);
    }
  }

  /** Switch the quote to one stock piece's exact price (or back to the custom estimate). Re-prices at once: a new version, which needs its own approval. */
  function priceAs(sku: string, label: string) {
    void act(async () => { const r = await jewellerApi.edit(d!.quote_id, { sku }); window.history.replaceState(null, "", `/jeweller/quotes/${r.quote_id}`); return r; },
      (r) => `${label}: new version ${r.quote_id} needs your approval`, true);
  }

  return (
    <div>
      <p style={{ marginBottom: 10 }}><Link to="/jeweller" className="btn ghost sm"><Icon name="back" /> Approvals</Link></p>
      <div className="page-head">
        <div className="row" style={{ gap: 12 }}>
          <h1>Quote {d.quote_id}</h1>
          <span className="muted">v{d.version}</span>
          <span className={`badge dot ${st.tone}`}>{st.label}</span>
        </div>
        <Link to={`/jeweller/cases/${d.case_id}/trace`} className="btn sm"><Icon name="activity" /> Trace</Link>
      </div>

      {error && <p role="alert" className="error" style={{ marginBottom: 12 }}>{error}</p>}
      <div className="stack" style={{ marginBottom: 18 }}>
        {d.needs_close_look && pending && (
          <div className="notice warn" role="note">
            <Icon name="alert" />
            <div><strong>Look closer before approving.</strong>
              <div style={{ marginTop: 6 }}>{flags.map((f) => <span key={f} className={`badge ${flagTone(f)}`} style={{ margin: "2px 5px 2px 0" }}>{f.replace(/[:_]/g, " ")}</span>)}</div>
            </div>
          </div>
        )}
        {!pending && (
          <div className={`notice ${d.status === "rejected" || d.status === "customer_declined" ? "bad" : d.status === "superseded" ? "" : "ok"}`} role="status">
            <Icon name={d.status === "rejected" || d.status === "customer_declined" ? "x" : "check"} />
            <div>{d.status === "sent" || d.status === "accepted" ? `Approved by ${d.approved_by}. Quote sent to the customer${d.job_ticket_id ? `; job ticket ${d.job_ticket_id} opened` : ""}.`
              : d.status === "rejected" ? `Rejected by ${d.approved_by}: ${d.rejected_reason || "no reason given"}.`
              : d.status === "customer_declined" ? "The customer decided not to proceed after the follow-up."
              : d.status === "superseded" ? "Superseded by a newer version; open the latest version from the list below."
              : `Status: ${d.status}.`}</div>
          </div>
        )}
      </div>

      {d.bundle && <BundlePanel key={(d.bundle as Json).id as string + String((d.bundle as Json).status)} bundle={d.bundle as Json} quoteId={d.quote_id as string} busy={busy} onDecide={decideBundle} />}

      <nav className="asec-nav" aria-label="Steps of this quote">
        {steps.map((st2) => <button key={st2.id} type="button" onClick={() => jump(st2.id)}><span>{st2.n}</span>{st2.label}</button>)}
      </nav>

      <div className="asec-list">
        <ApprovalSection id="request" n={n("request")} title="Customer request" hint="What the customer wrote and how the assistant replied"
          badge={<><span className="badge">{(d.language as string) === "ar" ? "Arabic" : "English"}</span><span className="badge">{(d.conversation as Json[]).length} messages</span></>}
          open={open.request} onToggle={() => toggle("request")}>
          <div className="thread">
            {(d.conversation as Json[]).map((m, i) => (
              <div key={i} className={`t ${m.direction}`}><span className="who">{m.direction === "in" ? "Customer" : "Agent"}</span>{m.body}</div>
            ))}
          </div>
        </ApprovalSection>

        <ApprovalSection id="spec" n={n("spec")} title="Spec" hint="What was gathered, how sure we are, and where it came from"
          badge={flaggedRows > 0 ? <span className="badge warn">{flaggedRows} need a look</span> : <span className="badge ok">all clear</span>}
          open={open.spec} onToggle={() => toggle("spec")}>
          <div className="table-wrap">
            <table>
              <thead><tr><th>Field</th><th>Value</th><th>Confidence</th><th>Source</th></tr></thead>
              <tbody>
                {(d.spec_rows as Json[]).map((r, i) => (
                  <tr key={`${r.field}-${i}`} className={r.flagged ? "flagged" : ""}>
                    <td>{r.label ?? r.field.replace(/_/g, " ")}</td>
                    <td>{r.value ?? <em className="muted">missing</em>}</td>
                    <td>{r.value ? <Confidence value={r.confidence} /> : "-"}</td>
                    <td>{r.source ?? "-"}{r.flagged && <span className="flag" aria-label="needs a closer look" style={{ color: "var(--warn)" }}> ⚑</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </ApprovalSection>

        {hasPhoto && (
          <ApprovalSection id="photo" n={n("photo")} title="Reference image breakdown" hint="The customer's photo, with what the analysis found drawn on it"
            badge={photoVerified && (d.photo?.annotations as Json[] | undefined)?.length
              ? <span className="badge">{(d.photo.annotations as Json[]).length} marks</span> : undefined}
            open={open.photo} onToggle={() => toggle("photo")}>
              <div className="photo-grid">
                <div>
                  {photoUrl && <PhotoAnalysis url={photoUrl} annotations={(d.photo?.annotations as Json[] | undefined) ?? []}
                    verification={photoStatus ?? "unavailable"} />}
                  {photoNote && <p className="muted small">{photoNote}</p>}
                </div>
                <div className="stack">
                  {d.photo?.available && (
                    <div className="notice" role="note">
                      <Icon name="image" />
                      <div>
                        {photoVerified ? (
                          <>
                            <strong>{photoStatus === "confirmed" ? "Read from the photo" : "Confirmed photo findings"}</strong>
                            {photoNotes.length > 0
                              ? <ul className="read-list">{photoNotes.map((nt) => <li key={nt}>{nt}</li>)}</ul>
                              : <p className="muted small">No photo findings passed the vision cross-check.</p>}
                            {d.photo.conflict && photoStatus === "confirmed" && <p className="small" style={{ color: "var(--warn)", marginTop: 6 }}><strong>Photo and request differ:</strong> {d.photo.conflict}</p>}
                            {photoWarnings.map((w) => <p key={w} className="muted small">⚠ {w}</p>)}
                            <p className="muted small">Any colour or stone count shown comes from image analysis only. Karat, weight, size and stone type cannot be read from a photo.</p>
                            {photoStatus === "review" && photoUrl && <button type="button" className="btn ghost sm" disabled={busy} onClick={checkPhotoAgain}>
                              {busy ? "Checking photo…" : "Run vision check again"}
                            </button>}
                          </>
                        ) : (
                          <>
                            <strong>Photo findings are not verified</strong>
                            <p className="muted small">
                              A vision-model check was unavailable, so these findings are hidden.
                            </p>
                            {photoUrl && <button type="button" className="btn ghost sm" disabled={busy} onClick={checkPhotoAgain}>
                              {busy ? "Checking photo…" : "Run vision check"}
                            </button>}
                          </>
                        )}
                      </div>
                    </div>
                  )}
                  {d.photo && !d.photo.available && <p className="muted small">The photo could not be analysed: {(d.photo.warnings as string[]).join(" ")}</p>}
                </div>
              </div>
            </ApprovalSection>
        )}

        <ApprovalSection id="quote" n={n("quote")} title="Quote and fit to the request" hint="The price, line by line, and whether it matches what the customer asked for"
          badge={<span className={`badge ${quote.kind === "exact" ? "ok" : "gold"}`}>{quote.kind === "exact" ? "Exact price" : "Estimate"} · AED {range(quote.total_low, quote.total_high)}</span>}
          open={open.quote} onToggle={() => toggle("quote")}>
          <div className="quote-grid">
            <div className="stack">
              {d.fit && <FitCard fit={d.fit as Json} total={{ low: quote.total_low, high: quote.total_high }} />}
            </div>
            <div className="card flush" style={{ boxShadow: "none" }}>
              <div className="price-total">
                <div><div className="muted small">{quote.kind === "exact" ? "Total including VAT" : "Estimated total including VAT"}</div><div className="amount"><small>AED</small>{range(quote.total_low, quote.total_high)}</div></div>
              </div>
              <div className="meta-line">
                <span>Gold {aed(quote.gold_rate_aed_per_g)} AED/g <code className="chip">{quote.gold_rate_id}</code></span>
                <span>Weight {quote.weight_low_g === quote.weight_high_g ? quote.weight_low_g : `${quote.weight_low_g}-${quote.weight_high_g}`} g</span>
                {quote.kind !== "exact" && <span className="warn" style={{ color: "var(--warn)" }}>Weight is estimated: confirm it below</span>}
              </div>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Line</th><th className="num">AED</th><th>Source</th></tr></thead>
                  <tbody>
                    {(quote.lines as Json[]).map((l, i) => (
                      <tr key={i}>
                        <td>{l.label}<div className="formula">{l.formula}</div></td>
                        <td className="num">{range(l.low, l.high)}</td>
                        <td>{(l.source_ids as string[]).map((sid) => <code key={sid} className="chip">{sid}</code>)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {(quote.assumptions as string[]).length > 0 && <div className="body">{(quote.assumptions as string[]).map((a) => <p key={a} className="muted small">• {a}</p>)}</div>}
            </div>
          </div>
        </ApprovalSection>

        <ApprovalSection id="stock" n={n("stock")} title="Closest stock pieces" hint="Exact prices; switch the quote to a piece if it suits the customer better"
          badge={<span className="badge">{matches.length} pieces</span>} open={open.stock} onToggle={() => toggle("stock")}>
          <p className="muted small" style={{ margin: "0 0 10px" }}>
            "Use this piece" switches the quote to that stock item's exact price instead of the custom estimate. It creates a new version that needs your approval.
            {pending && !d.bundle && !awaitingCustomerFollowup && d.chosen_sku ? <> <button type="button" className="btn ghost sm" disabled={busy} onClick={() => priceAs("__custom__", "Back to the custom estimate")}>Use the custom estimate instead</button></> : null}
          </p>
          {matches.length === 0 && <p className="muted">No stock pieces.</p>}
          {compare && photoUrl && (
            <div className="compare" data-testid="photo-compare">
              <figure>
                <img src={photoUrl} alt="Customer's photo" />
                <figcaption>Customer's photo</figcaption>
              </figure>
              <figure>
                {compare.image_url ? <img src={compare.image_url as string} alt={`Stock piece ${compare.sku}`} /> : <div className="compare-empty muted small">No photo for this piece</div>}
                <figcaption>{(compare.name_en as string) ?? compare.sku} · {compare.sku as string} · match {Math.round((compare.match_score as number) * 100)}%</figcaption>
              </figure>
            </div>
          )}
          <div className="match-list">
            {matches.map((m) => (
              <div key={m.sku} className={`match${d.chosen_sku === m.sku ? " chosen" : ""}`}>
                {m.image_url
                  ? <img className="match-thumb" src={m.image_url as string} alt={`${m.name_en ?? m.sku}`} title="Compare with the customer's photo" tabIndex={0}
                      aria-pressed={compare?.sku === m.sku} onClick={() => setCompareSku(m.sku as string)} onKeyDown={(e) => { if (e.key === "Enter") setCompareSku(m.sku as string); }} />
                  : <div className="match-thumb empty" aria-hidden="true" />}
                <div><strong>{m.name_en ?? m.sku}</strong> <code className="chip">{m.sku}</code></div>
                <div className="price">{m.total ? `AED ${aed(m.total)}` : <em className="muted">{m.price_error ?? "not priced"}</em>}</div>
                <div className="muted small">match {Math.round(m.match_score * 100)}%{m.reliable ? "" : " (not an exact match)"}
                  {(m.reasons as string[] | undefined)?.length ? <div style={{ color: "var(--warn)" }}>Differs: {(m.reasons as string[]).join("; ")}</div> : null}
                </div>
                {pending && !d.bundle && !awaitingCustomerFollowup ? (
                  d.chosen_sku === m.sku
                    ? <span className="badge ok" style={{ justifySelf: "end" }}>In use</span>
                    : <button type="button" className="btn sm" style={{ justifySelf: "end" }} disabled={busy || !m.total}
                        title={m.total ? `Price the quote as ${m.sku}: AED ${aed(m.total)}` : "This piece cannot be priced"}
                        onClick={() => priceAs(m.sku as string, `Switched to ${m.sku}`)}>Use this piece</button>
                ) : <span />}
              </div>
            ))}
          </div>
        </ApprovalSection>

        {pending && !d.bundle && !awaitingCustomerFollowup && (
          <ApprovalSection id="edit" n={n("edit")} title="Edit and re-price" hint="Change the piece, weight, making charge, karat, colour or size; creates a new version"
            open={open.edit} onToggle={() => toggle("edit")}>
            <div style={{ display: "grid", gap: 14 }}>
              <p className="muted small">Editing re-prices with the pricing engine and supersedes this version, which then needs its own approval. The new version is checked against the customer's original request before you approve it.</p>
              <div className="field-grid">
                <label className="field">Piece
                  <select value={edit.sku} onChange={(e) => setEdit({ ...edit, sku: e.target.value })}>
                    <option value={CUSTOM}>Custom piece (estimate)</option>
                    {(d.matches as Json[]).map((m) => <option key={m.sku} value={m.sku}>{m.sku} · {m.name_en}</option>)}
                  </select>
                </label>
                <label className="field">Confirmed weight (g)
                  <input inputMode="decimal" value={edit.weight} onChange={(e) => setEdit({ ...edit, weight: e.target.value })} placeholder="optional" />
                </label>
                <label className="field">Making charge (AED, flat)
                  <input inputMode="decimal" value={edit.making} onChange={(e) => setEdit({ ...edit, making: e.target.value })} placeholder="use price book" />
                </label>
                <label className="field">Karat
                  <select value={edit.karat} onChange={(e) => setEdit({ ...edit, karat: e.target.value })}><option value="">keep</option>{KARATS.map((k) => <option key={k} value={k}>{k}K</option>)}</select>
                </label>
                <label className="field">Colour
                  <select value={edit.colour} onChange={(e) => setEdit({ ...edit, colour: e.target.value })}><option value="">keep</option>{COLOURS.map((c) => <option key={c}>{c}</option>)}</select>
                </label>
                <label className="field">Ring size
                  <input inputMode="decimal" value={edit.ringSize} onChange={(e) => setEdit({ ...edit, ringSize: e.target.value })} placeholder="keep" />
                </label>
              </div>
              <div><button type="button" className="btn" disabled={busy} onClick={applyEdits}>Re-price</button></div>
            </div>
          </ApprovalSection>
        )}

        <ApprovalSection id="versions" n={n("versions")} title="Versions" hint="Every price this request has had"
          badge={<span className="badge">{(d.versions as Json[]).length}</span>} open={open.versions} onToggle={() => toggle("versions")}>
          <ul className="versions">
            {(d.versions as Json[]).map((v) => (
              <li key={v.id} className="row between"><span><Link to={`/jeweller/quotes/${v.id}`}>{v.id}</Link> · v{v.version} · {(STATUS[v.status]?.label ?? v.status)}</span><span className="muted">AED {range(v.total_low, v.total_high)}</span></li>
            ))}
          </ul>
        </ApprovalSection>
      </div>

      {pending && !d.bundle && (
        <section className="card approval-followup-card" role="region" aria-label="Agent follow-up">
          <header>
            <div>
              <h2>Continue with the chat agent</h2>
              <p className="muted small">Give the agent an instruction to send a customer-ready follow-up. This does not send the quote.</p>
            </div>
          </header>
          <div className="body">
            {awaitingCustomerFollowup ? (
              <div className="approval-followup pending" role="status">
                <strong>Waiting for the customer's reply</strong>
                <p className="small">Approval is paused. The agent will handle the customer's response before the quote can be approved.</p>
                {d.followup_instruction && <p className="small"><strong>Agent instruction:</strong> {d.followup_instruction}</p>}
              </div>
            ) : (
              <div className="approval-followup">
                <label className="field" htmlFor="approval-followup-instruction">
                  Instruction for the agent
                  <textarea id="approval-followup-instruction" rows={3} maxLength={1200} value={followupInstruction}
                    disabled={busy}
                    onChange={(e) => { setFollowupInstruction(e.target.value); setFollowupError(""); setFollowupStatus(""); }}
                    placeholder="Ask a question, clarify an option, or explain what the customer should consider." />
                </label>
                <button type="button" className="btn" disabled={busy || !followupInstruction.trim()} onClick={() => void sendFollowup()}>
                  {busy ? "Sending…" : "Send follow-up"}
                </button>
              </div>
            )}
            {followupError && <p className="error" role="alert">{followupError}</p>}
            {followupStatus && <p className="approval-followup-status" role="status">{followupStatus}</p>}
            {followupThreads.length > 0 && (
              <div className="approval-followup-history" aria-label="Follow-up conversation history">
                <h3>Follow-up conversation</h3>
                {followupThreads.map((thread, index) => {
                  const outcome = thread.outcome as string | null;
                  const status = outcome === "customer_confirmed" ? "Customer confirmed"
                    : outcome === "customer_declined" ? "Customer declined"
                      : outcome === "customer_requested_change" ? "Customer requested a change"
                        : outcome === "jeweller_rejected" ? "Rejected by jeweller"
                          : "Waiting for customer";
                  return (
                    <section className="approval-followup-entry" key={`${thread.started_at}-${index}`}>
                      <div className="row between">
                        <strong>Instruction: {thread.instruction as string}</strong>
                        <span className="badge">{status}</span>
                      </div>
                      <div className="approval-followup-messages">
                        {((thread.messages ?? []) as Json[]).map((message, messageIndex) => (
                          <div className={`approval-followup-message ${message.direction === "in" ? "customer" : "agent"}`} key={`${message.ts}-${messageIndex}`}>
                            <strong>{message.direction === "in" ? "Customer" : "Agent"}</strong>
                            <p dir="auto">{(message.body as string) || (message.has_image ? "Photo attached" : "")}</p>
                          </div>
                        ))}
                      </div>
                    </section>
                  );
                })}
              </div>
            )}
          </div>
        </section>
      )}

      {pending && !d.bundle && (
        <div className="decision-bar" role="region" aria-label="Decision">
          {ackRequired.length > 0 && (
            <fieldset className="ack" style={{ border: "none", padding: 0, margin: 0, flexBasis: "100%" }}>
              <legend className="small"><strong>The customer never confirmed these price-driving details. Acknowledge each one to approve:</strong></legend>
              {ackRequired.map((f) => (
                <label key={f} className="small" style={{ display: "flex", gap: 8, alignItems: "center" }}>
                  <input type="checkbox" checked={acked.includes(f)} onChange={(e) => setAcked(e.target.checked ? [...acked, f] : acked.filter((x) => x !== f))} />
                  <span>{ACK_TEXT[f] ?? f}</span>
                </label>
              ))}
            </fieldset>
          )}
          {d.fit?.budget && d.fit.budget.status !== "within" && (
            <span className="fit-warn" role="alert"><Icon name="alert" /> {d.fit.budget.status === "over" ? "Over" : "May exceed"} the customer's AED {aed(d.fit.budget.budget)} budget by {d.fit.budget.status === "over" ? "" : "up to "}AED {aed(d.fit.budget.over_by)}</span>
          )}
          <span className="muted small grow" style={{ minWidth: 200 }}>
            {awaitingCustomerFollowup ? "Approval is paused until the customer replies." : "Nothing is sent to the customer until you approve."}
          </span>
          <input className="reason" aria-label="Reason for rejecting" value={rejectReason} onChange={(e) => setRejectReason(e.target.value)} placeholder="Reason for rejecting (optional)" style={{ maxWidth: 280 }} />
          <button type="button" className="btn danger" disabled={busy} onClick={() => act(() => jewellerApi.reject(d.quote_id, rejectReason), () => "Quote rejected")}><Icon name="x" /> Reject</button>
          {!awaitingCustomerFollowup && <button type="button" className="btn success" disabled={busy || !allAcked} onClick={() => act(() => jewellerApi.approve(d.quote_id, acked), () => "Approved: the quote was sent to the customer")}><Icon name="check" /> Approve and send</button>}
        </div>
      )}
    </div>
  );
}
