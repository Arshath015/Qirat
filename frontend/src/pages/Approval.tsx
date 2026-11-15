import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError, aed, Json, jewellerApi, range } from "../api";
const ThreeViewer = lazy(() => import("../components/ThreeViewer")); // keeps three.js out of the main bundle

const CUSTOM = "__custom__";
const KARATS = [24, 22, 21, 18, 14, 9];
const COLOURS = ["yellow", "white", "rose"];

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

export default function Approval() {
  const { quoteId = "" } = useParams();
  const [d, setD] = useState<Json | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [rejectReason, setRejectReason] = useState("");
  const [show3d, setShow3d] = useState(false);
  const [photoUrl, setPhotoUrl] = useState("");
  const [photoNote, setPhotoNote] = useState("");
  const [edit, setEdit] = useState<Json>({ sku: "", weight: "", making: "", karat: "", colour: "", ringSize: "" });

  const load = useCallback(async (id: string) => {
    try {
      const q = await jewellerApi.quote(id);
      setD(q);
      setEdit({ sku: q.chosen_sku ?? CUSTOM, weight: q.confirmed_weight_g ?? "", making: q.making_override_aed ?? "",
                karat: "", colour: "", ringSize: "" });
      setError("");
    } catch (e) { setError(e instanceof ApiError ? e.message : "Could not load the quote."); }
  }, []);

  useEffect(() => { void load(quoteId); }, [quoteId, load]);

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
  const quote = d.quote as Json;

  async function act(fn: () => Promise<Json>) {
    setBusy(true);
    try { const r = await fn(); setD(r); setError(""); } catch (e) { setError(e instanceof ApiError ? e.message : "Action failed."); }
    setBusy(false);
  }

  function applyEdits() {
    const body: Json = { sku: edit.sku || undefined };
    if (edit.weight !== "") body.confirmed_weight_g = edit.weight; else if (d!.confirmed_weight_g) body.clear_confirmed_weight = true;
    if (edit.making !== "") body.making_override_aed = edit.making; else if (d!.making_override_aed) body.clear_making_override = true;
    if (edit.karat) body.karat = Number(edit.karat);
    if (edit.colour) body.colour = edit.colour;
    if (edit.ringSize !== "") body.ring_size = edit.ringSize;
    void act(async () => { const r = await jewellerApi.edit(d!.quote_id, body); window.history.replaceState(null, "", `/jeweller/quotes/${r.quote_id}`); return r; });
  }

  return (
    <div>
      <p><Link to="/jeweller">← Queue</Link></p>
      <header className="row between">
        <h1>Quote {d.quote_id} <small>v{d.version}</small></h1>
        <span className={`pill ${d.status}`}>{d.status.replace("_", " ")}</span>
      </header>
      {error && <p role="alert" className="error">{error}</p>}
      {d.needs_close_look && pending && (
        <div className="banner warn" role="note">
          <strong>Look closer before approving.</strong> Flags: {d.flags.join(", ")}
        </div>
      )}
      {!pending && <div className="banner" role="status">
        {d.status === "sent" ? `Approved by ${d.approved_by}. Quote sent to the customer${d.job_ticket_id ? `; job ticket ${d.job_ticket_id} opened` : ""}.`
          : d.status === "rejected" ? `Rejected by ${d.approved_by}: ${d.rejected_reason || "no reason given"}.`
          : d.status === "superseded" ? "Superseded by a newer version; open the latest version from the list below."
          : `Status: ${d.status}.`}
      </div>}

      <div className="grid">
        <section className="card">
          <h2>Spec</h2>
          <table>
            <thead><tr><th>Field</th><th>Value</th><th>Confidence</th><th>Source</th></tr></thead>
            <tbody>
              {(d.spec_rows as Json[]).map((r) => (
                <tr key={r.field} className={r.flagged ? "flagged" : ""}>
                  <td>{r.field.replace("_", " ")}</td>
                  <td>{r.value ?? <em className="muted">missing</em>}</td>
                  <td>{r.value ? <Confidence value={r.confidence} /> : "-"}</td>
                  <td>{r.source ?? "-"}{r.flagged && <span className="flag" aria-label="needs a closer look"> ⚑</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {photoUrl && <figure><img src={photoUrl} alt="Customer reference photo" className="preview" /><figcaption>Customer's reference photo (visible to you only).</figcaption></figure>}
          {d.photo?.available && (
            <div className="banner" role="note">
              <strong>Read from the photo</strong>
              <ul>{(d.photo.notes as string[]).map((n) => <li key={n}>{n}</li>)}</ul>
              {(d.photo.warnings as string[]).map((w) => <p key={w} className="muted">⚠ {w}</p>)}
              <p className="muted">Colour and stone count come from image analysis only. Karat, weight, size and stone type cannot be read from a photo.</p>
            </div>
          )}
          {d.photo && !d.photo.available && <p className="muted">The photo could not be analysed: {(d.photo.warnings as string[]).join(" ")}</p>}
          {photoNote && <p className="muted">{photoNote}</p>}
        </section>

        <section className="card">
          <h2>Price</h2>
          <p className="muted">
            {quote.kind === "exact" ? "Exact price" : "Estimate: weight is guessed from the request, confirm it below"} ·
            gold rate {aed(quote.gold_rate_aed_per_g)} AED/g ({quote.gold_rate_id}) · weight {quote.weight_low_g === quote.weight_high_g ? quote.weight_low_g : `${quote.weight_low_g}-${quote.weight_high_g}`} g
          </p>
          <table className="lines">
            <thead><tr><th>Line</th><th className="num">AED</th><th>Source</th></tr></thead>
            <tbody>
              {(quote.lines as Json[]).map((l, i) => (
                <tr key={i}>
                  <td>{l.label}<div className="formula">{l.formula}</div></td>
                  <td className="num">{range(l.low, l.high)}</td>
                  <td>{(l.source_ids as string[]).map((s) => <code key={s} className="chip">{s}</code>)}</td>
                </tr>
              ))}
              <tr className="total"><td>Total (incl. VAT)</td><td className="num">{range(quote.total_low, quote.total_high)}</td><td /></tr>
            </tbody>
          </table>
          {(quote.assumptions as string[]).map((a) => <p key={a} className="muted">• {a}</p>)}
        </section>

        <section className="card">
          <h2>Closest stock pieces</h2>
          {(d.matches as Json[]).length === 0 && <p className="muted">No stock pieces.</p>}
          <ul className="matches">
            {(d.matches as Json[]).map((m) => (
              <li key={m.sku} className={d.chosen_sku === m.sku ? "chosen" : ""}>
                <div><strong>{m.name_en ?? m.sku}</strong> <code className="chip">{m.sku}</code></div>
                <div className="muted">match {Math.round(m.match_score * 100)}%{m.reliable ? "" : " (below auto-select threshold)"}</div>
                <div>{m.total ? `AED ${aed(m.total)} exact` : <em className="muted">{m.price_error ?? "not priced"}</em>}</div>
                {pending && <button type="button" disabled={busy} onClick={() => setEdit({ ...edit, sku: m.sku })}>Use this piece</button>}
              </li>
            ))}
          </ul>
        </section>

        <section className="card">
          <h2>Preview</h2>
          {d.preview.status === "ok" && d.preview.image_url ? (
            <figure>
              <img src={d.preview.image_url} alt="Illustration of the requested piece" className="preview" />
              <figcaption>{d.preview.label}</figcaption>
            </figure>
          ) : <p className="muted">No preview ({d.preview.status ?? "not rendered"}{d.preview.error ? `: ${d.preview.error}` : ""}). The quote does not depend on it.</p>}
          {d.preview.glb_url && (
            <>
              <button type="button" onClick={() => setShow3d(!show3d)}>{show3d ? "Hide 3D model" : "Show 3D model"}</button>
              {show3d && <Suspense fallback={<p className="muted">Loading 3D viewer…</p>}><ThreeViewer url={d.preview.glb_url} /></Suspense>}
              <p className="muted">{d.preview.glb_note}</p>
            </>
          )}
        </section>

        {pending && (
          <section className="card wide">
            <h2>Edit and re-price</h2>
            <p className="muted">Editing creates a new version priced by the pricing engine and supersedes this one.</p>
            <div className="form">
              <label>Piece
                <select value={edit.sku} onChange={(e) => setEdit({ ...edit, sku: e.target.value })}>
                  <option value={CUSTOM}>Custom piece (estimate)</option>
                  {(d.matches as Json[]).map((m) => <option key={m.sku} value={m.sku}>{m.sku} · {m.name_en}</option>)}
                </select>
              </label>
              <label>Confirmed weight (g)
                <input inputMode="decimal" value={edit.weight} onChange={(e) => setEdit({ ...edit, weight: e.target.value })} placeholder="optional" />
              </label>
              <label>Making charge (AED, flat)
                <input inputMode="decimal" value={edit.making} onChange={(e) => setEdit({ ...edit, making: e.target.value })} placeholder="use price book" />
              </label>
              <label>Karat
                <select value={edit.karat} onChange={(e) => setEdit({ ...edit, karat: e.target.value })}>
                  <option value="">keep</option>{KARATS.map((k) => <option key={k} value={k}>{k}K</option>)}
                </select>
              </label>
              <label>Colour
                <select value={edit.colour} onChange={(e) => setEdit({ ...edit, colour: e.target.value })}>
                  <option value="">keep</option>{COLOURS.map((c) => <option key={c}>{c}</option>)}
                </select>
              </label>
              <label>Ring size
                <input inputMode="decimal" value={edit.ringSize} onChange={(e) => setEdit({ ...edit, ringSize: e.target.value })} placeholder="keep" />
              </label>
            </div>
            <button type="button" disabled={busy} onClick={applyEdits}>Re-price</button>
          </section>
        )}

        {pending && (
          <section className="card wide decision">
            <h2>Decision</h2>
            <p className="muted">Nothing is sent to the customer until you approve.</p>
            <div className="row">
              <button type="button" className="primary" disabled={busy} onClick={() => act(() => jewellerApi.approve(d.quote_id))}>
                Approve and send
              </button>
              <input aria-label="Reason for rejecting" value={rejectReason} onChange={(e) => setRejectReason(e.target.value)} placeholder="Reason (optional)" />
              <button type="button" className="danger" disabled={busy} onClick={() => act(() => jewellerApi.reject(d.quote_id, rejectReason))}>Reject</button>
            </div>
          </section>
        )}

        <section className="card wide">
          <h2>Versions and conversation</h2>
          <ul className="versions">
            {(d.versions as Json[]).map((v) => (
              <li key={v.id}><Link to={`/jeweller/quotes/${v.id}`}>{v.id}</Link> v{v.version} · {v.status.replace("_", " ")} · AED {range(v.total_low, v.total_high)}</li>
            ))}
          </ul>
          <ol className="convo">
            {(d.conversation as Json[]).map((m, i) => <li key={i} className={m.direction} dir="auto"><span>{m.direction === "in" ? "Customer" : "Agent"}:</span> {m.body}</li>)}
          </ol>
          <p><Link to={`/jeweller/cases/${d.case_id}/trace`}>View trace of every step</Link></p>
        </section>
      </div>
    </div>
  );
}
