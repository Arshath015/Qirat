import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { aed, ApiError, Json, jewellerApi, range } from "../api";
import Icon from "../components/Icon";
import { useToast } from "../components/Toast";

function ago(ts: string): string {
  const d = new Date(ts.endsWith("Z") ? ts : `${ts}Z`).getTime();
  if (Number.isNaN(d)) return "";
  const m = Math.max(0, Math.round((Date.now() - d) / 60000));
  if (m < 1) return "just now";
  if (m < 60) return `${m} min ago`;
  const h = Math.round(m / 60);
  return h < 24 ? `${h} h ago` : `${Math.round(h / 24)} d ago`;
}

const flagTone = (f: string) => (f.startsWith("over_budget") || f.startsWith("unsupported") || f.startsWith("implausible") ? "bad" : "warn");
const flagLabel = (f: string) => (f === "size_unconfirmed" ? "size to confirm" : f.replace(/[:_]/g, " "));

export default function Queue() {
  const [data, setData] = useState<Json | null>(null);
  const [rate18, setRate18] = useState<Json | null>(null);
  const [error, setError] = useState("");
  const nav = useNavigate();
  const toast = useToast();

  const load = useCallback(async () => {
    try {
      setData(await jewellerApi.queue());
      setError("");
      jewellerApi.rates().then((r) => setRate18((r.rates as Json[]).find((x) => x.karat === 18) ?? null)).catch(() => undefined);
    } catch (e) { setError(e instanceof ApiError ? e.message : "Could not load the queue."); }
  }, []);

  useEffect(() => {
    void load();
    const t = setInterval(load, 10000);
    return () => clearInterval(t);
  }, [load]);

  if (error && !data) return <p role="alert" className="error">{error}</p>;
  if (!data) return <p className="muted">Loading…</p>;
  const pending = data.pending as Json[];
  const attention = data.needs_attention as Json[];
  const reminders = (data.reminders ?? []) as Json[];

  async function remind(id: number, send: boolean) {
    try {
      await (send ? jewellerApi.sendReminder(id) : jewellerApi.dismissReminder(id));
      toast(send ? "Follow-up sent to the customer" : "Follow-up dismissed");
      await load();
    } catch (e) { setError(e instanceof ApiError ? e.message : "Could not update the reminder."); }
  }

  return (
    <div>
      <div className="page-head">
        <div><h1>Approvals</h1><p>Nothing reaches a customer until you approve it here.</p></div>
        <button type="button" className="btn" onClick={() => void load()}>Refresh</button>
      </div>
      {error && <p role="alert" className="error" style={{ marginBottom: 12 }}>{error}</p>}

      <div className="kpis">
        <div className="card kpi"><div className="label">Waiting for approval</div><div className="value">{pending.length}</div><div className="note">{pending.length ? "Oldest first" : "All caught up"}</div></div>
        <div className="card kpi"><div className="label">Needs attention</div><div className="value">{attention.length}</div><div className="note">Stuck or escalated cases</div></div>
        <div className="card kpi"><div className="label">Follow-ups to send</div><div className="value">{reminders.length}</div><div className="note">Drafted for your review</div></div>
        <div className="card kpi"><div className="label">18K gold today</div><div className="value">{rate18 ? aed(rate18.rate_aed_per_g) : "n/a"}</div><div className="note">{rate18 ? (rate18.stale ? "Stale: update the rate" : "AED per gram") : "No rate logged"}</div></div>
      </div>

      <div className="card flush">
        <header><h2>Quotes waiting for your decision</h2></header>
        {pending.length === 0 ? (
          <div className="empty"><Icon name="check" /> Nothing is waiting for approval.</div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Quote</th><th>Request</th><th className="num">Total (AED)</th><th>Flags</th><th>Waiting</th></tr></thead>
              <tbody>
                {pending.map((q) => (
                  <tr key={q.quote_id} className="clickable" onClick={() => nav(`/jeweller/quotes/${q.quote_id}`)}>
                    <td><Link to={`/jeweller/quotes/${q.quote_id}`} onClick={(e) => e.stopPropagation()}><strong>{q.quote_id}</strong></Link>
                      {q.bundle ? <div><span className="badge warn" title={(q.bundle as Json).kind === "karats" ? "The same piece in two karats, decided together" : "A custom quote and a stock piece, decided together"}>{(q.bundle as Json).kind === "karats" ? "Two karats" : "Custom + stock"}</span></div> : <div className="muted small">v{q.version} · {q.kind === "exact" ? "exact" : "estimate"}</div>}</td>
                    <td><strong>{q.summary}</strong>{q.has_photo && <> <Icon name="image" label="has a photo" /></>}<div className="muted small">{q.request}</div></td>
                    <td className="num"><strong>{range(q.total_low, q.total_high)}</strong>
                      {q.bundle ? <div className="muted small">or {aed((q.bundle as Json).stock_total as string)} {(q.bundle as Json).kind === "karats" ? "at" : "for"} {(q.bundle as Json).stock_name as string}</div> : null}</td>
                    <td>{(q.flags as string[]).filter((f) => !f.startsWith("bundle:")).length ? (q.flags as string[]).filter((f) => !f.startsWith("bundle:")).map((f) => <span key={f} className={`badge ${flagTone(f)}`} style={{ margin: "1px 4px 1px 0" }}>{flagLabel(f)}</span>) : <span className="muted">none</span>}</td>
                    <td className="muted">{ago(q.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {reminders.length > 0 && (
        <section className="section">
          <h2>Follow-ups to send</h2>
          {reminders.map((r) => (
            <div key={r.reminder_id} className="card"><div className="body row between">
              <div><strong>{r.quote_id}</strong><div className="muted small" style={{ maxWidth: 640 }}>{r.draft}</div></div>
              <div className="row"><button type="button" className="btn sm primary" onClick={() => remind(r.reminder_id, true)}>Send</button><button type="button" className="btn sm" onClick={() => remind(r.reminder_id, false)}>Dismiss</button></div>
            </div></div>
          ))}
        </section>
      )}

      {attention.length > 0 && (
        <section className="section">
          <h2>Needs attention</h2>
          {attention.map((c) => (
            <div key={c.case_id} className="card attention" data-testid="attention-case">
              <div className="body">
                <div className="row between">
                  <div><strong>{c.case_id}</strong> <span className="badge warn">Needs attention</span></div>
                  <Link to={`/jeweller/cases/${c.case_id}/trace`}>View trace</Link>
                </div>
                <p style={{ margin: "8px 0 2px" }}><strong>What happened:</strong> {c.reason ?? c.price_failure ?? c.escalation}</p>
                {c.next_step && <p className="muted small" style={{ margin: "0 0 8px" }}><strong>What to do:</strong> {c.next_step}</p>}
                {c.request && <p className="small" style={{ margin: "0 0 8px" }}><strong>Customer asked:</strong> {c.request}</p>}
                {(c.spec_rows ?? []).length > 0 && (
                  <table className="spec-table small"><thead><tr><th>Detail</th><th>Value</th><th>Source</th></tr></thead><tbody>
                    {(c.spec_rows as Json[]).map((r, i) => (
                      <tr key={`${r.field as string}-${i}`}><td>{(r.field as string).replace(/_/g, " ")}</td><td>{String(r.value)}</td><td className="muted">{(r.source as string) ?? ""}</td></tr>
                    ))}
                  </tbody></table>
                )}
              </div>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}
